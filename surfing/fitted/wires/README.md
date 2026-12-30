# Locate overlap loss in the routed tile

Start with TX48 and TX49 on the [fixed-spine tile](../../extracted/README.md#test-the-complete-tile).
These two transmitters feed the late input of all eight weak ANDs in the
first zero word at TT, 1.8 V and 25 °C. Their false rails have 48.90 and
40.44 fF of wire capacitance. The [measurements](results.json) use the
schematic devices with `--resize --boost --taper` and a 1.2 ns period.

## Read the skew

Each path lists the transmitter and its two buffers. The `skew_ps` entries
are the contributions to the late minus early input rise at half supply.
For gate 652 the paths are 48 → 161 → 387 and 19 → 103 → 270.

| Contribution in array order | Skew (ps) |
| --- | ---: |
| Launch pin arrival | 37.540 |
| Transmitter delay | 74.489 |
| First buffer delay | 32.939 |
| Second buffer delay | −11.511 |
| Three driver-to-sink wire delays combined | 2.441 |

Each cell delay runs from its input pin to the driver end of its output
wire. This includes the cost of driving the wire capacitance. The last
row measures the remaining delay to each sink. The early pulse lasts
154.314 ps. A 135.897 ps skew leaves just 18.417 ps of common high time.

For each product, subtract the later rise from the earlier fall. The
72 ps screen uses the largest `sand` minimum in the [TT table](../tt.json).
It flags six products with full output peaks along with the eight weak
ones. Use it to select paths for transistor checks. For each second-level
buffer, `extension_by_driver_ps` gives the largest extra high time its two
sinks need to reach 72 ps with fixed rises. Eight single-strength buffers
need extensions, up to 53.583 ps at buffer 270. Across all 256 products,
the minimum gap from the later first fall to the earlier second rise is
876.094 ps. Adding 54 ps to all first falls still leaves 822.094 ps at
half supply. Check return below 10%, recovery and new rise times in the
[modified circuit](../../extracted/README.md#restore-the-overlap-at-the-partial-products).

XOR 1086 has a separate problem. The inputs to buffer 883 and XOR 872
enable them 64.094 ps apart. XOR 872 takes another 32.624 ps longer to
reach its sink. Both pins at XOR 1086 reach full voltage, but their pulses
overlap for only 52.487 ps and its output peaks at 1.469 V.

## Rank a second route

[The estimator](prefix.py) fits a pair of linear least-squares models to
the first zero word. The two columns predict delay from the launch pin to
the product input and the pulse width there. Features are a constant, TX
wire capacitance in fF, then `C/s` and `1 − 1/s` for each successive buffer
with [strength](../../drive/resize.py) `s`, followed by the two successive
differences in timing pin arrivals in ps. All capacitances are for false
rails. The constant baseline uses the training means and each TX launch time.

Training uses 256 input pins sourced by TX0–15 and TX32–47. The 64 test
products take both inputs from TX16–31 and TX48–63. These products share
no data drivers with the fit. Six have peaks below 1.62 V. Error is
predicted minus measured overlap. All three rows use the same 72 ps screen.

| Predictor | Mean absolute error (ps) | Error range (ps) | Weak flagged | False alarms |
| --- | ---: | ---: | ---: | ---: |
| Constant delays and widths | 33.29 | −28.54 to +112.08 | 0/6 | 0 |
| Wire loads and measured timing pins | 10.04 | −28.33 to +30.00 | 5/6 | 3 |
| Wire loads and [clock-only pins](../../tree/spines_boost.json) | 11.15 | −29.71 to +32.06 | 5/6 | 2 |

Both fitted rows miss gate 649. The clock-only control omits tapering.
The largest TX load in training is 19.35 fF, well below the 48.90 fF
test maximum. The fit omits pulse amplitude and slew, and cannot qualify
a new route, a changed reset or a transmitter size.

Using the [local-spine clock](../../tree/local_spines_boost_taper.json)
with the same fit and recomputed buffer strengths puts seven products
below the screen. Inspect 548, 557, 549, 558 and 556 first. Each joins an
early TX56–58 path to a late TX9 or TX11 path. Separately inspect the weak
launch peaks at TX0–7. These are priorities for the original transmitters
and reset on this route. The ranking has no connected validation there.

## Reproduce

From `wave-physical`, run the five offline checks with Python and NumPy.
They compare the saved measurements to the [independent product check](../../extracted/evidence/first_products.json)
and verify the timing records.

```sh
python3 -B -m unittest discover -s surfing/fitted/wires
```

To regenerate the JSON, keep the [wire builds](../../wires/README.md)
for `spines` and `local_spines` and their matching timing reports. The
script reads the [complete tile run](../../extracted/README.md#test-the-complete-tile)
through the first sample at or after 2150 ps, including the second word's
product input rises. The prefix hash covers the ordered signal names and
those binary samples. The command writes the report to standard output.

```sh
OPENBLAS_NUM_THREADS=1 python3 -B surfing/fitted/wires/prefix.py
```
