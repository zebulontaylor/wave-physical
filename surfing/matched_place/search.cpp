// The legal-site moves and bin accounting come from compact_route/squeeze.cpp.
// A cost term can touch data rails and both timing trees on the same move.
#include <algorithm>
#include <cmath>
#include <tuple>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

struct Cell {
    int width, x, y, mirror, mobile;
    std::vector<int> nets;
};

struct Pin {
    int cell, dx, dy;
};

struct Wire {
    std::vector<Pin> pins;
    double ref, current, cx, cy;
    int epoch = -1;
};

struct Term {
    int role;
    std::vector<int> wires;
    double weight, target, cost;
    int seen = -1;
};

class Placement {
    int rows, sites;
    std::vector<Cell> cells;
    std::vector<Term> terms;
    std::vector<Wire> wires;
    int epoch = 0;
    std::vector<int> owner, movers;
    std::mt19937 random;
    double phase_weight, balance_weight, leaf_weight;
    double penalty;
    struct Bin {
        int used = 0;
        double limit;
        int seen = -1;
        int delta = 0;
    };
    std::vector<Bin> bins;
    int bin_count;
    double density_cost;
    static constexpr int bin_width = 42, bin_height = 4;

    int choose(int choices) {return random() % choices;}
    int jitter(int width) {return choose(2 * width + 1) - width;}
    int &at(int x, int y) {return owner[y * sites + x];}

    void mark(const Cell &c, int value) {
        std::fill_n(&at(c.x, c.y), c.width, value);
    }

    // Integrate each cell's width across the touched bins. Hot spots in the
    // first product layer force long detours even for a short bounding box.
    template<typename Action>
    void charge(int x, int y, int width, Action action) {
        int end = x + width;
        while (x < end) {
            int column = x/bin_width;
            int last = std::min(end, (column+1)*bin_width);
            action(bins[y/bin_height*bin_count + column], last-x);
            x = last;
        }
    }

    // Search for a contiguous free interval within three cell widths.
    int legal(int i, int x, int y) {
        int w = cells[i].width;
        int start = std::max(0, x - 2*w);
        int end = std::min(sites, x + 3*w);
        int best = -1;
        for (int p = start, gap = 0; p < end; ++p) {
            gap = at(p, y) < 0 ? gap + 1 : 0;
            if (gap >= w) {
                int left = p + 1 - w;
                // A one-site gap cannot accept a filler. All moving cells
                // are at least two sites wide, so removal is always safe.
                if (left > 0 && at(left-1, y) < 0 &&
                    (left == 1 || at(left-2,y) >= 0)) continue;
                if (p+1 < sites && at(p+1, y) < 0 &&
                    (p+2 == sites || at(p+2,y) >= 0)) continue;
                if (best < 0 || std::abs(x-left) < std::abs(x-best))
                    best = left;
                if (left >= x) break;
            }
        }
        return best;
    }

    // Two- and three-pin nets use their bounding box. For larger nets we
    // use the Manhattan MST with the driver as root, matching pre_rc.
    double cap(int id) {
        Wire &w = wires[id];
        if (w.epoch == epoch) return w.current;
        w.epoch = epoch;
        using Point = std::pair<int,int>;
        Point points[16];
        int n = 0;
        int xmin = 10000000, ymin = xmin, xmax = 0, ymax = 0;
        for (auto &pin : w.pins) {
            const auto &c = cells[pin.cell];
            int x = 460*c.x + (c.mirror ? 460*c.width - pin.dx : pin.dx);
            int y = 5440*c.y + (c.y % 2 ? 5440 - pin.dy : pin.dy);
            points[n++] = {x,y};
            xmin = std::min(x,xmin);
            xmax = std::max(x,xmax);
            ymin = std::min(y,ymin);
            ymax = std::max(y,ymax);
        }
        int dx = xmax-xmin, dy = ymax-ymin;
        if (n > 3) {
            dx = dy = 0;
            for (int i = 1; i < n; ++i) {
                int best = 10000000, a = 0, b = i;
                for (int j = 0; j < i; ++j)
                    for (int k = i; k < n; ++k) {
                        int d = std::abs(points[j].first - points[k].first)
                              + std::abs(points[j].second - points[k].second);
                        if (d < best || (d == best && std::tie(points[j],points[k])
                                                    < std::tie(points[a],points[b]))) {
                            best = d; a = j; b = k;
                        }
                    }
                dx += std::abs(points[a].first - points[b].first);
                dy += std::abs(points[a].second - points[b].second);
                std::swap(points[i],points[b]);
            }
        }
        return w.current = (dx*w.cx+dy*w.cy)/1000.;
    }

    static double sq(double v) { return v*v; }

    double cost(const Term &term) {
        auto &ids = term.wires;
        auto delta = [&](int i) { return cap(ids[i])-wires[ids[i]].ref; };
        // A common shift in both assist pulses cancels. Penalize departures
        // from the measured stage median, using ps/fF sensitivity estimates.
        if (term.role == 3) {
            double dt = 1.25*(delta(0)+delta(1)) + 1.5*(delta(2)-delta(3));
            return phase_weight*sq(term.target+dt);
        }
        double a = cap(ids[0]);
        auto excess = [&](double c) {return sq(std::max(0.,c-term.target));};
        if (term.role == 0) {
            double b = cap(ids[1]);
            return 20.*(term.weight*(sq(a)+sq(b)) + balance_weight*sq(a-b)
                        + penalty*(excess(a)+excess(b)));
        }
        double weight = term.role == 1 ? leaf_weight : 1.7;
        return 20.*weight*(term.weight*sq(a) + .5*penalty*excess(a));
    }

    void move(int i, int step, int radius, double temp) {
        auto &a = cells[i];
        int ax = a.x, ay = a.y, am = a.mirror;
        int x = std::clamp(ax + jitter(radius), 0, sites-a.width);
        int y = std::clamp(ay + jitter(1+radius/12), 0, rows-1);
        if (choose(10) == 0) { x = ax; y = ay; }
        int j = at(x + a.width/2, y);
        if (j == i || (j >= 0 && !cells[j].mobile)) j = -1;
        auto &b = cells[j < 0 ? i : j];
        int bx = b.x, by = b.y;
        mark(a, -1);
        if (j >= 0) {
            mark(b, -1);
            x = bx + (b.width - a.width)/2;
        }
        int dest = legal(i,x,y);
        bool moved = dest >= 0;
        if (moved) {
            a.x = dest; a.y = y;
            mark(a,i);
            if (j >= 0) {
                int other = legal(j, ax + (a.width-b.width)/2, ay);
                if (other >= 0) {
                    b.x = other; b.y = ay;
                    mark(b,j);
                } else moved = false;
            }
        }
        if (moved) {
            ++epoch;
            double delta = 0;
            Bin *affected[8];
            int count = 0;
            auto adjust = [&](int x, int y, int width, int sign) {
                charge(x, y, width, [&](Bin &bin, int amount) {
                    if (bin.seen != step) {
                        bin.seen = step;
                        bin.delta = 0;
                        affected[count++] = &bin;
                    }
                    bin.delta += sign * amount;
                });
            };
            adjust(ax, ay, a.width, -1);
            adjust(a.x, a.y, a.width, 1);
            if (j >= 0) {
                adjust(bx, by, b.width, -1);
                adjust(b.x, b.y, b.width, 1);
            }
            for (int k = 0; k < count; k++) {
                auto &bin = *affected[k];
                double old = std::max(0., bin.used-bin.limit);
                double now = std::max(0., bin.used+bin.delta-bin.limit);
                delta += density_cost * (now*now - old*old);
            }
            for (auto cell : {i,j}) {
                if (cell < 0) continue;
                for (auto key : cells[cell].nets) {
                    auto &net = terms[key];
                    if (net.seen == step) continue;
                    net.seen = step;
                    delta += cost(net) - net.cost;
                }
            }
            if (delta <= 0 || random() < random.max() * std::exp(-delta/temp)) {
                for (int k = 0; k < count; k++)
                    affected[k]->used += affected[k]->delta;
                for (auto key : a.nets) terms[key].cost = cost(terms[key]);
                if (j >= 0)
                    for (auto key : b.nets) terms[key].cost = cost(terms[key]);
                return;
            }
            if (j >= 0) mark(b,-1);
        }
        if (dest >= 0) mark(a,-1);
        a.x = ax; a.y = ay; a.mirror = am;
        mark(a,i);
        if (j >= 0) {
            b.x = bx; b.y = by;
            mark(b,j);
        }
    }

public:
    void run() {
        int count, links, seed, passes, n_wires;
        std::cin >> rows >> sites >> count >> links >> n_wires >> seed >> passes;
        std::cin >> phase_weight >> balance_weight >> leaf_weight;
        double fill;
        std::cin >> fill;
        owner.resize(rows * sites, -1);
        cells.resize(count);
        terms.resize(links);
        wires.resize(n_wires);
        bin_count = (sites+bin_width-1)/bin_width;
        for (int y = 0; y < rows; y += bin_height)
            for (int x = 0; x < sites; x += bin_width) {
                double limit = fill * std::min(bin_width, sites-x) * std::min(bin_height, rows-y);
                bins.push_back(Bin{0,limit});
            }
        random.seed(seed);
        for (int i = 0; i < count; ++i) {
            auto &c = cells[i];
            std::cin >> c.width >> c.x >> c.y >> c.mirror >> c.mobile;
            if (c.width <= 0 || c.width > bin_width || c.x < 0 || c.x > sites - c.width
                || c.y < 0 || c.y >= rows)
                throw std::invalid_argument("invalid cell footprint");
            mark(c, i);
            charge(c.x, c.y, c.width, [](Bin &bin, int amount) {bin.used += amount;});
            if (c.mobile) movers.push_back(i);
        }
        for (int i = 0; i < n_wires; ++i) {
            int degree;
            auto &w = wires[i];
            std::cin >> degree >> w.cx >> w.cy;
            if (degree < 2 || degree > 16) throw std::invalid_argument("invalid net degree");
            w.pins.resize(degree);
            for (auto &pin : w.pins)
                std::cin >> pin.cell >> pin.dx >> pin.dy;
            w.ref = cap(i);
        }
        for (int i = 0; i < links; ++i) {
            auto &term = terms[i];
            std::cin >> term.role >> term.weight >> term.target;
            term.wires.resize(term.role == 0 ? 2 : term.role == 3 ? 4 : 1);
            for (int &w : term.wires) {
                std::cin >> w;
                for (auto &pin : wires.at(w).pins) {
                    auto &ids = cells.at(pin.cell).nets;
                    if (ids.empty() || ids.back() != i) ids.push_back(i);
                }
            }
        }
        int step = 0;
        for (int k = 0; k < passes; ++k) {
            double t = k / (passes-1.);
            penalty = std::pow(24., t);
            ++epoch;
            density_cost = 15 + penalty * 5.;
            for (auto &net : terms) net.cost = cost(net);
            int radius = 8 + 38*(1-t);
            double temperature = 700. * std::pow(.001, t);
            for (int i = 0; i < 9; ++i) {
                std::shuffle(movers.begin(), movers.end(), random);
                for (int m : movers)
                    move(m, step++, radius, temperature);
            }
        }
        for (const auto &cell : cells)
            std::cout << cell.x << ' ' << cell.y << ' ' << cell.mirror << '\n';
    }
};

int main() {
    std::cin.exceptions(std::ios::failbit | std::ios::badbit);
    Placement().run();
}
