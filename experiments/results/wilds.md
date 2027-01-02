# Thousands of towns

Made with `uv run python experiments/wilds.py speed`, `past` and `asleep` (8 seeds, 6 for `asleep`, 20 towns of the wilds beside the three
listed ones, 240 days). Times are from one run on a 4-core cloud machine.

## Time

```
    100 towns beyond: opens in 0.15 s, save 27 KB, 4 made, 24 ms a day
  1,000 towns beyond: opens in 0.18 s, save 27 KB, 4 made, 27 ms a day
 10,000 towns beyond: opens in 0.43 s, save 27 KB, 4 made, 30 ms a day
100,000 towns beyond: opens in 3.81 s, save 27 KB, 4 made, 60 ms a day
from day 0: 12 towns made on the way through 5, slowest day 0.7 s
from day 180: 11 towns made on the way through 5, slowest day 5.4 s
from day 1000: 11 towns made on the way through 5, slowest day 5.8 s
```

The slowest day is the one on which a traveller sets off: the towns around the place they're going to are made then, two or
three at a time. In those runs the towns left behind still run in full, because nobody has been gone for 120 days.

## Towns made late beside towns that were there all along

"All along" towns traded with their neighbours from the first day. "Made late" towns were made on day 240, with the
past they had on their own. Means over the last 30 days; quests are those open at the end.

```
farms (72 towns)            all along  made late
  hungry a day                   0.03       0.08
  quests open                    0.01       0.44
  coin                       16363.68   17941.08
  food price                     3.08       3.71
  iron_ore price                 8.81      22.14
  tools price                   34.28      57.01
  weapons price                 50.60      81.34

market (50 towns)            all along  made late
  hungry a day                   0.03       0.12
  quests open                    0.00       2.36
  coin                       18496.26   18117.32
  food price                     3.35       3.34
  iron_ore price                 7.38       6.86
  tools price                   35.70      24.50
  weapons price                 52.53      35.53

mine (38 towns)            all along  made late
  hungry a day                   1.00       1.54
  quests open                    0.29       8.79
  coin                       21713.63   18530.18
  food price                     3.54       4.45
  iron_ore price                 6.99       7.63
  tools price                   35.84      22.28
  weapons price                 50.66      33.93
```

## Towns that slept beside towns that stayed quiet

All towns were seen on day 1. From day 120 those of the wilds were quiet, and in "slept" they slept from day 150 to day
479. Means over the last 30 days, which a sleeping town lives when it catches up. Neither has quests, because neither
has woken yet.

```
203 towns seen, others quiet (0 asleep): 150 ms a day, sleeping towns take 0.0 MB
203 towns seen, others asleep (195 asleep): 31 ms a day, sleeping towns take 11.2 MB

farms (55 towns)                quiet      slept
  hungry a day                   0.09       0.09
  quests open                    0.00       0.00
  coin                       13197.85   16107.33
  food price                     2.85       2.73
  iron_ore price                18.34      32.00
  tools price                   24.99      26.39
  weapons price                 69.64     133.84

market (35 towns)                quiet      slept
  hungry a day                   0.36       0.36
  quests open                    0.00       0.00
  coin                       23197.66   19134.49
  food price                     3.43       3.47
  iron_ore price                 6.85       6.46
  tools price                   19.01      18.60
  weapons price                 35.54      35.51

mine (30 towns)                quiet      slept
  hungry a day                   1.04       1.04
  quests open                    0.00       0.00
  coin                       23189.00   20634.63
  food price                     3.53       3.73
  iron_ore price                 4.85       3.02
  tools price                   16.02      14.94
  weapons price                 21.59      21.23
```
