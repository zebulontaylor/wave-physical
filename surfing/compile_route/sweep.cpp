// Evaluate the trial moves from optimizer.Sites in their original order.
// Distances are integer nm. Keep the floating-point operation order of
// compile_rc/model.py and the placement costs, including ties in Prim's tree.
#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <tuple>
#include <vector>

using std::abs;
using std::max;
using std::min;
using std::vector;

struct Pose {
    int x, y, flip_x, flip_y;
};
struct Cell {
    Pose pose;
    vector<int> nets;
};
struct Pin {
    int cell, x, y, mirror_x, mirror_y;
};
struct Point {
    int x, y;
};
struct Geometry {
    vector<Point> points;
    int left, bottom, right, top;
    double cap, resistance, length, cost;
};
struct Net {
    vector<Pin> pins;
    int positive, complement;
    double cap_limit, res_limit, tail, focus, scale, cx, cy;
    Geometry old, proposed;
    bool active = false;
    const Geometry &current() const { return active ? proposed : old; }
};
struct Bin {
    double load = 0, change = 0;
    int pins = 0;
    bool active = false;
};
struct Move {
    int cell;
    Pose pose;
};

class Evaluator {
    int side, step, margin;
    bool compensated;
    double weight, pair_limit, rx, ry, via;
    vector<Cell> cells;
    vector<Net> nets;
    vector<Bin> bins;
    vector<int> incident, pairs, touched;

    double resistance(int x, int y) const {
        return (rx*x + ry*y)/1000 + (x ? 2*via : 0.);
    }

    // Each pending point remembers the closest visited parent. A coincident
    // terminal adds a zero-length edge and inherits the same path resistance.
    void tree(Geometry &g, int &dx, int &dy) const {
        const auto &p = g.points;
        struct Vertex {
            int parent = 0, distance = std::numeric_limits<int>::max();
            int x = 0, y = 0;
        };
        vector<Vertex> vertices(p.size());
        int source = 0;
        dx = dy = 0;
        for (size_t count = 1; count < p.size(); ++count) {
            vertices[source].distance = -1;
            int next = -1;
            for (int j = 1; j < int(p.size()); ++j) {
                auto &v = vertices[j];
                if (v.distance < 0) continue;
                int d = abs(p[source].x-p[j].x) + abs(p[source].y-p[j].y);
                if (std::tie(d, p[source].x, p[source].y)
                    < std::tie(v.distance, p[v.parent].x, p[v.parent].y)) {
                    v.distance = d;
                    v.parent = source;
                }
                auto rank = [&](int i) {
                    const auto &a = p[vertices[i].parent];
                    return std::tie(vertices[i].distance, a.x, a.y, p[i].x, p[i].y);
                };
                if (next < 0 || rank(j) < rank(next)) next = j;
            }
            auto &v = vertices[next];
            int u = v.parent;
            int x = abs(p[next].x-p[u].x), y = abs(p[next].y-p[u].y);
            dx += x;
            dy += y;
            v.x = vertices[u].x+x;
            v.y = vertices[u].y+y;
            g.resistance = max(g.resistance, resistance(v.x, v.y));
            source = next;
        }
    }

    void measure(const Net &n, Geometry &g) const {
        g.points.clear();
        for (const auto &pin : n.pins) {
            int x = pin.x, y = pin.y;
            if (pin.cell >= 0) {
                const auto &c = cells[pin.cell].pose;
                x += c.x + c.flip_x * pin.mirror_x;
                y += c.y + c.flip_y * pin.mirror_y;
            }
            g.points.push_back({x, y});
        }
        auto root = g.points.front();
        g.left = g.right = root.x;
        g.bottom = g.top = root.y;
        for (auto p : g.points) {
            g.left = min(g.left, p.x);
            g.right = max(g.right, p.x);
            g.bottom = min(g.bottom, p.y);
            g.top = max(g.top, p.y);
        }
        int dx = g.right-g.left, dy = g.top-g.bottom;
        g.resistance = 0.;
        if (g.points.size() > 3) {
            tree(g, dx, dy);
        } else {
            for (auto p : g.points)
                g.resistance = max(g.resistance, resistance(abs(p.x-root.x), abs(p.y-root.y)));
        }
        g.length = (dx+dy)/1000.;
        g.cap = (n.cx*dx+n.cy*dy)/1000.;
        g.cost = g.cap*(1. + g.cap/n.scale + g.resistance/1000.);
    }

    int index(int x, int y) const {
        if (x < 0 || y < 0 || x >= side || y >= side)
            throw std::invalid_argument("placement bin outside die");
        return x*side+y;
    }

    // Use a dense scratch grid, but only visit changed bins. First-touch
    // order matches Python dict insertion order, even when shifts cancel.
    void charge(const Geometry &g, int sign) {
        // The half-row margin can extend past a boundary port into bin -1.
        int l = g.left-margin+step, r = g.right+margin+step;
        int b = g.bottom-margin+step, t = g.top+margin+step;
        int x0 = l/step, y0 = b/step;
        int x1 = (r-(margin != 0))/step, y1 = (t-(margin != 0))/step;
        double density;
        if (margin) {
            density = g.length / (double(r-l)*(t-b));
        } else {
            density = 0.35 + double(x1-x0+y1-y0)/((x1-x0+1)*(y1-y0+1));
            for (auto p : g.points) ++bins[index(p.x/step+1, p.y/step+1)].pins;
        }
        for (int x = x0; x <= x1; ++x) {
            int width = min(r, (x+1)*step)-max(l, x*step);
            for (int y = y0; y <= y1; ++y) {
                int k = index(x, y);
                auto &bin = bins[k];
                if (!bin.active) {
                    touched.push_back(k);
                    bin.active = true;
                }
                double value = density;
                if (margin) {
                    value *= width;
                    value *= min(t, (y+1)*step)-max(b, y*step);
                } else {
                    while (bin.pins) {
                        value += 0.5;
                        --bin.pins;
                    }
                }
                bin.change += sign*value;
            }
        }
    }

    double score() {
        constexpr double reject = std::numeric_limits<double>::infinity();
        double delta = 0;
        for (int id : incident) {
            auto &n = nets[id];
            auto &g = n.proposed;
            measure(n, g);
            if ((n.cap_limit >= 0 && g.cap > n.cap_limit) ||
                (n.res_limit >= 0 && g.resistance > n.res_limit))
                return reject;
            delta += g.cost-n.old.cost;
        }
        for (int id : pairs) {
            const auto &a = nets[id], &b = nets[a.complement];
            double pair = abs(a.current().cap-b.current().cap);
            if (margin && pair > pair_limit) return reject;
            delta += pair - abs(a.old.cap-b.old.cap);
        }
        if (margin && delta >= -1e-9) return reject;
        for (int id : incident) {
            charge(nets[id].proposed, 1);
            charge(nets[id].old, -1);
        }
        double sum = 0., correction = 0.;
        for (int k : touched) {
            const auto &bin = bins[k];
            double v = bin.change, w = bin.load;
            double term = margin ? v*(v+2*w) : std::pow(w+v, 6.) - std::pow(w, 6.);
            double total = sum + term;
            // Python 3.12 switched sum(float) to compensated summation.
            if (compensated)
                correction += abs(sum) >= abs(term) ? (sum-total)+term : (term-total)+sum;
            sum = total;
        }
        delta += weight*(sum+correction);
        for (int id : incident) {
            const auto &n = nets[id];
            if (n.tail) {
                double tail = std::pow(n.proposed.cap/n.tail, 6.) - std::pow(n.old.cap/n.tail, 6.);
                delta += n.tail*5*tail;
                if (n.focus) delta += n.focus*(n.proposed.cost-n.old.cost);
            }
        }
        return delta;
    }

    double trial(vector<Move> &moves, bool accept) {
        incident.clear();
        pairs.clear();
        touched.clear();
        for (auto &m : moves) {
            auto &c = cells.at(m.cell);
            std::swap(c.pose, m.pose);
            for (int id : c.nets) {
                if (nets[id].active) continue;
                incident.push_back(id);
                nets[id].active = true;
                if (nets[id].positive >= 0) pairs.push_back(nets[id].positive);
            }
        }
        std::sort(incident.begin(), incident.end());
        std::sort(pairs.begin(), pairs.end());
        pairs.erase(std::unique(pairs.begin(), pairs.end()), pairs.end());
        double delta = score();
        if (!accept)
            for (auto &m : moves) std::swap(cells[m.cell].pose, m.pose);
        for (int id : incident) {
            auto &n = nets[id];
            if (accept) std::swap(n.old, n.proposed);
            n.active = false;
        }
        for (int k : touched) {
            auto &b = bins[k];
            if (accept) b.load += b.change;
            b.change = 0.;
            b.active = false;
        }
        return delta;
    }

public:
    void run() {
        auto &in = std::cin;
        int count, wires, occupied;
        in >> count >> wires >> occupied >> side >> step >> margin
           >> compensated >> weight >> pair_limit >> rx >> ry >> via;
        cells.resize(count);
        nets.resize(wires);
        bins.resize(size_t(side)*side);
        auto pose = [&](Pose &p) { in >> p.x >> p.y >> p.flip_x >> p.flip_y; };
        for (auto &c : cells) pose(c.pose);
        for (int id = 0; id < wires; ++id) {
            auto &n = nets[id];
            int degree;
            in >> n.positive >> n.complement >> n.cap_limit >> n.res_limit
               >> n.tail >> n.focus >> n.scale >> n.cx >> n.cy >> degree;
            n.pins.resize(degree);
            for (auto &p : n.pins) {
                in >> p.cell >> p.x >> p.y >> p.mirror_x >> p.mirror_y;
                if (p.cell >= 0) cells.at(p.cell).nets.push_back(id);
            }
            measure(n, n.old);
        }
        for (int i = 0; i < occupied; ++i) {
            int x, y;
            in >> x >> y;
            in >> bins[index(x+1, y+1)].load;
        }

        int trials;
        vector<Move> moves, best;
        while (in >> trials && trials) {
            double lowest = 0.;
            best.clear();
            for (int i = 0; i < trials; ++i) {
                int size;
                in >> size;
                moves.resize(size);
                for (auto &m : moves) {
                    in >> m.cell;
                    pose(m.pose);
                }
                double value = trial(moves, false);
                if (std::isfinite(value)) std::cout << value << ' ';
                else std::cout << "- ";
                if (value < lowest) {
                    lowest = value;
                    best = moves;
                }
            }
            if (!best.empty()) trial(best, true);
            std::cout << std::endl;
        }
    }
};

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);
    std::cin.exceptions(std::ios::failbit | std::ios::badbit);
    std::cout.precision(std::numeric_limits<double>::max_digits10);
    try {
        Evaluator().run();
    } catch (const std::exception &error) {
        std::cerr << "placement scorer: " << error.what() << '\n';
        return 1;
    }
}
