// Move and swap cells on legal sites. Use the rail bounding boxes as a wire
// capacitance proxy and increase the cost of the longest rails during cooling.
#include <algorithm>
#include <cmath>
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

struct Net {
    int role;
    std::vector<Pin> pins;
    double cost;
    int seen = -1;
};

class Placement {
    int rows, sites;
    std::vector<Cell> cells;
    std::vector<Net> nets;
    std::vector<int> owner, movers;
    std::mt19937 random;
    double target_tx, target_logic, leaf_weight;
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
                if (best < 0 || std::abs(x-left) < std::abs(x-best))
                    best = left;
                if (left >= x) break;
            }
        }
        return best;
    }

    double cost(const Net &net) const {
        int xmin = 10000000, ymin = xmin, xmax = 0, ymax = 0;
        for (auto &pin : net.pins) {
            const auto &c = cells[pin.cell];
            int x = 460*c.x + (c.mirror ? 460*c.width - pin.dx : pin.dx);
            int y = 5440*c.y + (c.y % 2 ? 5440 - pin.dy : pin.dy);
            xmin = std::min(x,xmin);
            xmax = std::max(x,xmax);
            ymin = std::min(y,ymin);
            ymax = std::max(y,ymax);
        }
        // Fit to the routed compact control. The scale is in equivalent um.
        double span = (1.05*(xmax-xmin) + .95*(ymax-ymin)) / 1000.;
        if (net.role == 2) return leaf_weight * span * span;
        double excess = std::max(0., span - (net.role ? target_tx : target_logic));
        return span*span + penalty*excess*excess;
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
            a.x = dest; a.y = y; a.mirror = choose(2);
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
                    auto &net = nets[key];
                    if (net.seen == step) continue;
                    net.seen = step;
                    delta += cost(net) - net.cost;
                }
            }
            if (delta <= 0 || random() < random.max() * std::exp(-delta/temp)) {
                for (int k = 0; k < count; k++)
                    affected[k]->used += affected[k]->delta;
                for (auto key : a.nets) nets[key].cost = cost(nets[key]);
                if (j >= 0)
                    for (auto key : b.nets) nets[key].cost = cost(nets[key]);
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
        int count, links, seed, passes;
        std::cin >> rows >> sites >> count >> links >> seed >> passes;
        std::cin >> target_tx >> target_logic >> leaf_weight;
        double fill;
        std::cin >> fill;
        owner.resize(rows * sites, -1);
        cells.resize(count);
        nets.resize(links);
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
        for (int i = 0; i < links; ++i) {
            int degree;
            auto &net = nets[i];
            std::cin >> net.role >> degree;
            net.pins.resize(degree);
            for (auto &pin : net.pins) {
                std::cin >> pin.cell >> pin.dx >> pin.dy;
                cells.at(pin.cell).nets.push_back(i);
            }
        }
        int step = 0;
        for (int k = 0; k < passes; ++k) {
            double t = k / (passes-1.);
            penalty = std::pow(150., t);
            density_cost = 6 + penalty * .75;
            for (auto &net : nets) net.cost = cost(net);
            int radius = 16 + 100*(1-t);
            double temperature = 1500. * std::pow(.0007, t);
            for (int i = 0; i < 25; ++i) {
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
