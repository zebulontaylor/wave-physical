# Inspect routed TX4 loads

[The load table](loads.json) covers 64 four-output transmitters,
512 rails and 1,024 AND inputs in the [fanout route](../../wires/fanout.json).
Each row records wire capacitance, including its ground and coupling
components, and resistance to each sink. The SPEF excludes cell pin
capacitance. The wire-only median, 95th percentile and maximum are
22.027, 34.378 and 81.775 fF. The maximum path resistance is 206.192 Ω.

The table ranks each rail pair by its larger wire capacitance. Rank 128
is the lower of the two middle pairs. The median of all 256 pair maxima
is 23.303 fF.

| Rank | Pair | TX | Heavier rail (fF) | First ANDs |
| ---: | ---: | ---: | ---: | --- |
| 1 | 21 | 5 | 5.295 | 278, 279 |
| 128 | 176 | 44 | 23.213 | 304, 308 |
| 244 | 221 | 55 | 37.666 | 347, 351 |
| 256 | 181 | 45 | 81.775 | 313, 317 |

The earlier [140 µm test](../FANOUT.md#check-rail-voltage-after-adding-wire)
measured a weak TX4 pulse at 19.073 fF. Here 359 of 512 rails exceed
that capacitance. The earlier test used a single π section. These
routed nets branch and include coupling, so the count cannot predict
how many gates fail. Pulse amplitude and AND input overlap on this
route remain unverified.

From `wave-physical` with the [fanout build](../../wires/README.md) in
`build/surfing/wires/fanout`, check the SPEF pin map and reproduce the table.

```sh
python3 -B surfing/io/fanout_rc/loads.py
cmp surfing/io/fanout_rc/loads.json build/surfing/io/fanout_rc/loads.json
```
