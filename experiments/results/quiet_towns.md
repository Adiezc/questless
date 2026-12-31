# Quiet towns against towns in full

Made with `uv run python experiments/quiet_towns.py close` (8 seeds, 480 days, quiet from day 120, means
over days 150 to 480) and `speed --towns 300`. ± is how much the full runs differ from seed to seed.

```
300 towns, 0 quiet: 2067 ms a day
300 towns, 297 quiet: 230 ms a day

three_valleys, anvil:            in full     quiet  seed to seed
  hungry a day                   0.93      1.89     ± 2.08
  food made                     97.02     91.32     ± 2.98
  food used                     92.44     91.61     ± 2.53
  food came in                   2.14      0.85     ± 0.60
  food went out                  6.61      0.76     ± 1.60
  food price                     3.32      3.44     ± 0.16
  iron_ore made                  7.65      7.91     ± 3.42
  iron_ore used                  8.04     10.90     ± 4.27
  iron_ore came in               1.01      3.20     ± 0.73
  iron_ore went out              0.56      0.20     ± 0.35
  iron_ore price                 7.90      6.86     ± 2.49
  tools made                     2.76      3.86     ± 1.43
  tools used                     3.93      4.36     ± 1.05
  tools came in                  1.25      0.50     ± 0.73
  tools price                   44.52     32.51     ± 11.24
  weapons made                   0.84      1.06     ± 0.49
  weapons used                   1.36      1.05     ± 0.25
  weapons came in                0.56      0.00     ± 0.29
  weapons price                 61.80     40.45     ± 15.22
  coin                       12888.00  14104.12     ± 2884.81

three_valleys, stonepit:            in full     quiet  seed to seed
  hungry a day                   2.49      1.19     ± 3.00
  food made                     76.71     72.29     ± 3.84
  food used                     91.62     97.98     ± 6.34
  food came in                  14.85     25.67     ± 2.82
  food went out                  0.09      0.00     ± 0.19
  food price                     3.92      4.00     ± 0.12
  iron_ore made                 19.69     28.10     ± 5.68
  iron_ore used                 14.83     18.70     ± 5.10
  iron_ore came in               0.08      0.00     ± 0.23
  iron_ore went out              4.85      9.50     ± 1.48
  iron_ore price                 7.45      6.00     ± 1.08
  tools made                     4.64      6.32     ± 1.69
  tools used                     3.78      5.40     ± 0.84
  tools came in                  0.19      0.00     ± 0.28
  tools went out                 1.01      0.94     ± 0.69
  tools price                   35.56     15.75     ± 11.48
  weapons made                   1.85      2.02     ± 0.62
  weapons used                   1.52      1.75     ± 0.25
  weapons came in                0.12      0.00     ± 0.17
  weapons went out               0.44      0.27     ± 0.25
  weapons price                 52.70     22.33     ± 16.00
  coin                       19720.00  19675.25     ± 3326.52

hard_winter, anvil:            in full     quiet  seed to seed
  hungry a day                   2.99      1.49     ± 2.82
  food made                     93.99     83.18     ± 5.80
  food used                     89.74     91.76     ± 3.38
  food came in                   2.58      8.50     ± 1.20
  food went out                  6.77      0.01     ± 2.66
  food price                     3.32      3.57     ± 0.27
  iron_ore made                  3.92      7.77     ± 3.33
  iron_ore used                  2.65      7.83     ± 3.12
  iron_ore came in               0.12      0.57     ± 0.18
  iron_ore went out              1.43      0.54     ± 0.62
  iron_ore price                 4.96      7.83     ± 3.18
  tools made                     1.02      2.30     ± 1.16
  tools used                     3.08      2.55     ± 1.07
  tools came in                  2.06      0.24     ± 0.69
  tools price                   47.48     65.28     ± 10.49
  weapons made                   0.20      1.08     ± 0.28
  weapons used                   1.22      1.08     ± 0.38
  weapons came in                1.04      0.00     ± 0.31
  weapons price                 65.58     48.42     ± 11.52
  coin                        9132.38  11715.62     ± 1136.72

hard_winter, stonepit:            in full     quiet  seed to seed
  hungry a day                   1.29      2.56     ± 0.85
  food made                     76.35     67.88     ± 3.27
  food used                     93.07     94.94     ± 4.04
  food came in                  16.70     27.03     ± 3.65
  food went out                  0.30      0.00     ± 0.75
  food price                     3.95      3.84     ± 0.16
  iron_ore made                 20.77     22.56     ± 5.50
  iron_ore used                 18.66     16.42     ± 5.21
  iron_ore came in               0.55      0.01     ± 0.25
  iron_ore went out              2.81      6.50     ± 0.93
  iron_ore price                 7.56      6.61     ± 0.68
  tools made                     5.78      5.41     ± 1.73
  tools used                     4.02      4.63     ± 0.76
  tools went out                 1.77      0.79     ± 1.04
  tools price                   34.72     22.11     ± 10.86
  weapons made                   2.37      1.87     ± 0.62
  weapons used                   1.51      1.74     ± 0.22
  weapons went out               0.85      0.13     ± 0.41
  weapons price                 51.48     31.42     ± 15.58
  coin                       22517.88  17323.50     ± 1784.74

two_stations, cryos:            in full     quiet  seed to seed
  hungry a day                   0.80      0.28     ± 1.44
  oxygen made                  103.26    103.95     ± 4.93
  oxygen used                   99.52    100.09     ± 2.40
  oxygen came in                 2.36      0.00     ± 1.33
  oxygen went out                6.16      4.48     ± 2.35
  oxygen price                   3.82      3.62     ± 0.74
  ice made                     102.92    104.91     ± 4.80
  ice used                     103.26    103.95     ± 4.93
  ice came in                    4.05      0.07     ± 1.67
  ice went out                   4.04      1.71     ± 1.61
  ice price                      2.92      2.84     ± 0.34
  ore made                      10.80      7.15     ± 5.24
  ore used                      13.10      8.30     ± 6.30
  ore came in                    2.36      1.16     ± 1.12
  ore price                     10.46     13.20     ± 1.06
  parts made                     6.55      4.15     ± 3.15
  parts used                     5.15      3.31     ± 1.98
  parts came in                  0.06      0.03     ± 0.16
  parts went out                 1.42      0.87     ± 1.08
  parts price                   38.84     60.99     ± 15.50
  shield_cells made              0.74      1.37     ± 0.66
  shield_cells used              0.79      1.29     ± 0.60
  shield_cells came in           0.10      0.02     ± 0.10
  shield_cells went out          0.06      0.11     ± 0.09
  shield_cells price            70.51     47.20     ± 24.75
  coin                       22312.50  26864.25     ± 1813.94
```
