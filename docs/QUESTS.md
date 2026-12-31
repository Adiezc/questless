# More kinds of quests

Every world posts two kinds of job: bring goods to people who can't get them, and haul goods that
are stuck. A world file can ask for more kinds in its `[quests]` table. A world without the table
stays exactly as it was.

The rules are the same for all of them. A job is posted only when something in the world has gone
wrong, the reward is locked away before anyone sees it, and
`sim.explain(job_id)` shows the records it came from.

| Kind | What goes wrong | What the player does | Needs |
|---|---|---|---|
| [Guard](#guard-the-road) | Pirates hold up goods on the way to market | Leads armed hands and keeps goods safe | A [pirate crew](INSTITUTIONS.md) |

## Guard the road

```toml
[quests.guard]
days = 7       # a job asks for about as many units as are held up in this many days (1 to 30)
pay = 0.6      # share of what the goods kept safe are worth (above 0, at most 1)
hands = 5      # most armed hands one player can lead, all their jobs together (1 to 50)
hold = 5       # units each keeps safe in a day (1 to 1,000)
```

Every setting has the default shown, so `guard = {}` under `[quests]` is enough. Try it with
`questless run guarded_road`, or in Python:

```python
from questless import Simulation

sim = Simulation.from_scenario("guarded_road")
sim.step(3)
job = sim.contracts("open")[0]
print(job.reason)
# The Black Lantern is holding up about 31 food a day on the way to market;
# guard it until 217 have come through safely.

sim.accept(job.id)
sim.buy("food", 10)
sim.buy("weapons", 5)
sim.guard(job.id, 5)      # lead five hands from today, until you say otherwise
sim.step(2)
job.progress              # how many units are safe so far, under "kept"
```

- **When one is posted.** When raiders have held up at least a tenth of what was made of a good over
  three days, whether or not the owners bought it back. If all the owners are in one guild, it asks and
  pays if it can. Otherwise the town pays, unless it is short of its own reserve.
- **What it costs you.** Each hand eats a day's food and carries the weapon the town's guards carry,
  all from your own goods. Weapons wear out as fast as the guards' do. Hands you can't feed or arm
  stay at home that day.
- **What they do.** The town's guards face the crew first. Then your hands keep safe up to `hold`
  units each of what the crew would have taken. They guard only the good the job is about.
- **What you earn.** You are paid for units kept safe, so a quiet road pays nothing. The job ends
  by itself when enough are safe, and `deliver` hands it in early for a part of the pay. At the
  deadline, or once nobody has touched that good for `contracts.resolve_days` days, you are paid for
  what you kept safe.
- **Doing it badly.** If you kept less than half of what the job asked for, and the crew got more
  than you saved, it costs reputation, as letting any job run out does.
- **Who can't.** Anyone who runs a crew or has a seat in one. And nobody is paid to stop a crew that
  a player founded, or two friends could rob the road and be paid to guard it. So your hands stand
  aside when such a crew comes. Two gaps are left. Players can keep a world's own crew alive with
  gifts (`support`) and then guard against it, and a friend with a seat in that crew can choose to
  rob the goods you guard.
- **In a [realm](REALMS.md),** your hands go home when you leave town.
- **With [several players](SHARED_WORLDS.md),** a job counts towards the right to hold more only if
  at least half of what it asked for was kept safe, and not if you were in another town when it ended.

### What we measured

One scripted player took every guard job in `guarded_road.toml` for 200 days, on 20 seeds
(`experiments/guarding.py`). Standard errors are in brackets.

| | Hungry days (all people) | Carried off | Ransom paid | The player gained |
|---|---|---|---|---|
| No crew | 354 (13) | 0 units | 0 coin | - |
| A crew, and nobody guards | 1,767 (308) | 574 | 20,636 | - |
| A crew, and one player guards | 446 (85) | 40 | 8,321 | 2,746 coin (152) |

One player undid most of the crew's harm in this town. The crew never broke up: it lived on what
got past the guards. The player's gain includes goods still in hand at that day's prices.
