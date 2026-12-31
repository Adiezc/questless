# Found a guild and run it

A world's guilds take a share of what their members earn, help members who can't afford to keep
working, and pay for quests when members can't get something they need. A player can found one that
competes with them, choose what it charges and what it offers, and see who comes.

```python
sim.found_guild("free_guild", {
    "name": "Free Guild",
    "professions": ["miner", "blacksmith", "farmer"],
    "treasury": 500,                    # your own coin
    "dues_rate": 0.02,                  # share of each member's daily gain
    "relief_days": 2,                   # help a broke member up to this many days of food
    "max_daily_relief_share": 0.1,      # most of the treasury given away in one day
})
sim.guild("free_guild")                 # members, treasury, terms, and how many joined and left
sim.run_guild("free_guild", dues_rate=0.04, loan_limit=100)
sim.close_guild("free_guild")
```

Only `name`, `professions`, `treasury` and `dues_rate` are needed. The rest are the settings of the
world's own guilds:

| Setting | Default | Meaning |
|---|---|---|
| `relief_days` | 2 | Food a broke member is topped up to, in days, plus what they need to work. 0 for no relief |
| `max_daily_relief_share` | 0.05 | Most of the treasury given as relief in a day |
| `reserve` | 0 | Coin relief never touches |
| `loan_limit` | 0 | Most a member may owe. 0 for no loans |
| `loan_repay_share` | 0.5 | Share of each day's gain that goes to paying a loan back |

## Who joins

Everyone in a trade the guild takes thinks it over once every 30 days, on their own day.

1. **Whoever couldn't afford something in those 30 days** wants a guild with the money to get them
   back to work, by relief or by a loan.
2. **Then everyone wants the lowest dues,** and stays where they are if nothing is better.

Nobody moves while a quest is being done for them. If someone owes one of the
world's guilds for a loan, the new guild buys it. They stay if it can't afford to, or if a player's
guild would never lend that much. When someone leaves a player's guild, their loan is written off, so a
founder can't hold people by their debts or leave the world's guilds with the bill.

## What a founder can't do

- **Take trades that have no guild,** such as guards in the standard town. The town looks after them.
- **Choose how the guild pays for quests.** The founder may be the one taking them, so the most one
  quest may cost, how much is paid above market value and when the guild steps in are fixed.
- **Charge more than `max_dues`,** 0.2 unless the world's `[chartering]` law says otherwise. That law
  also sets the least starting coin and how many guilds and institutions one player may run.
- **Take money out.** Coin above `untaxed` pays the town's levy each day.
- **Profit from closing it.** What is left is split between the founder and the members in proportion
  to what each side paid in, so the founder gets back at most what they put in. Members go back to
  their trades' own guilds, once any quest the guild asked for on their behalf is over, and their loans are forgiven.

A guild doesn't fail when its treasury is empty. It just can't help anyone, and members who need help
look elsewhere.

## What we measured

A player founds a guild for all four guilded trades on day 20, puts in 500 coin and leaves it alone
for 180 days. These are averages over 20 seeds of `baseline.toml`, set against the same seed without
the guild, with the standard error in brackets:

| Guild | Members at the end | Its treasury at the end | Hungry days | Days people couldn't work |
|---|---|---|---|---|
| 1% dues, no help at all | 61 of 72 | 763 | 156 more (11) | 82 fewer (5) |
| 2% dues, up to 20% of the treasury a day in relief | 72 | 24 | 69 fewer (16) | 24 fewer (8) |
| 4% dues, up to 10% in relief, loans up to 150 | 69 | 40 | 44 fewer (41) | 72 fewer (15) |

Without a player's guild there were 354 hungry days and 538 days people couldn't work.

- **Low dues win members, even for a guild that does nothing.** The world's guilds charge 5%. Once
  people pay less, there is less help for whoever falls on hard times, and more of them go hungry.
- **The cheap guild was the safest for its founder,** who got back all 500 coin on closing it. The two
  that helped people gave nearly everything away, and their founders got back about 11 and 12.
- **Lending kept people working.** Whether it also meant fewer hungry days is within the noise.
- **After a mine collapse we can't say.** In `mine_disaster.toml` the hunger figures varied too much
  between seeds to tell the guilds apart.

These are results from one small model town, not claims about real guilds or unions.
