# Towns cut off, trading, and sharing taxes

`uv run python experiments/towns.py --seeds 10 --days 730`. Medians over 10 seeds. A hungry day is one person going without for over two days. Coin left is the coin in the town at the end, as a share of what it began with.

## Three Valleys

| Town | Roads | Hungry days, first 120 | Hungry days, last 120 | Coin left | Lowest coin left | Wages unpaid | Quests |
|---|---|---|---|---|---|---|---|
| anvil | cut off | 75 | 2.5 | 100% | 100% | 0 | 37 |
| anvil | roads | 267.5 | 303.5 | 45% | 18% | 62048 | 84.5 |
| anvil | roads and fund | 254 | 1 | 72% | 39% | 0 | 104.5 |
| harrow | cut off | 377.5 | 0 | 100% | 100% | 0 | 15.5 |
| harrow | roads | 0 | 0 | 115% | 75% | 0 | 64.5 |
| harrow | roads and fund | 0 | 0 | 121% | 91% | 0 | 55 |
| stonepit | cut off | 1302.5 | 1892.5 | 100% | 100% | 0 | 93.5 |
| stonepit | roads | 122 | 165.5 | 140% | 27% | 0 | 9 |
| stonepit | roads and fund | 142 | 227 | 116% | 67% | 0 | 9.5 |

## Two Stations

| Town | Roads | Hungry days, first 120 | Hungry days, last 120 | Coin left | Lowest coin left | Wages unpaid | Quests |
|---|---|---|---|---|---|---|---|
| cryos | cut off | 0 | 0 | 100% | 100% | 0 | 7 |
| cryos | roads | 3.5 | 4.5 | 183% | 36% | 0 | 157 |
| cryos | roads and fund | 3.5 | 0 | 122% | 100% | 0 | 164.5 |
| meridian | cut off | 2601.5 | 4177 | 100% | 100% | 0 | 370.5 |
| meridian | roads | 1327 | 3584 | 18% | 17% | 63570.5 | 171 |
| meridian | roads and fund | 1327 | 1204.5 | 79% | 69% | 0 | 218.5 |
