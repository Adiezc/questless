# Shared worlds: many players in one world

Status: design, 2026-12-31, with one experiment. None of it is in the engine yet. It covers M31.1
and leaves alt detection (the rest of M31) for later.

**The goal:** several people live in the same town. Each has their own coin, goods, jobs, post and
vote. What one does, the others feel, because there is one market and one board of jobs.

**Today:** the engine has one account, called `player`, and every action belongs to it.
`questless serve` has one password, and whoever holds it can also move time and cause disasters.

## 1. What must stay true

1. **Solo worlds don't change.** A world without a `[players]` table keeps its account, its saves,
   its state hash and its HTTP answers.
2. **A shared world still replays exactly**, from its rules and one ordered list of actions.
3. **No coin or goods appear because somebody joined.**
4. **More players must not mean less protection for the townspeople.**
5. **Nobody has to be online for the world to work.** Somebody away for a month can lose a job they
   took and a post they held. They keep their coin, goods and institutions.
6. **The engine never learns who anybody is.** It knows ids. Names, emails and passwords belong to
   the game, where they can be deleted.

## 2. What the experiment shows

[`experiments/many_players.py`](../experiments/many_players.py) gives scripted players accounts of
their own on today's engine: 10 seeds, 120 days, three troubled towns of 100 people. All the
numbers are in [the results](../experiments/results/many_players.md). These are medians.

**A town runs out of jobs before it runs out of room.**

| Players | Jobs delivered: iron shortage | Drought | Mine disaster |
|---|---|---|---|
| 1 | 13.5 | 15.5 | 45 |
| 2 | 14 | 19.5 | 55 |
| 4 | 16 | 19.5 | 69 |
| 8 | 14.5 | 19.5 | 75 |
| 16 | 14.5 | 19.5 | 75 |

From two to four players in the first two towns, and eight in the third, more people only share the
same work. That is right for an economy where jobs come from real needs, and inventing jobs to keep
people busy would break the one promise Questless makes. So a shared world needs **more people in
it** or **more to do than jobs**: posts, institutions, guilds, votes and trade. For eight players,
a town of 400 instead of 100 offered 1.1 to 6.6 times as many deliveries, depending on the trouble.
The limit of 12 jobs on the board at once stayed the same in those bigger towns, and it should
probably grow with them.

**One person can take every job, and a simple limit doesn't stop four.** The blockers here are
always quickest, take all they can and deliver nothing. Jobs delivered by eight honest players:

| Blockers | No limit | Three jobs at once | A limit people earn |
|---|---|---|---|
| 0 | 14.5 / 19.5 / 75 | 14.5 / 19.5 / 75 | 14.5 / 17.5 / 74 |
| 1 | 0 / 0 / 0 | 16.5 / 9 / 67.5 | 20.5 / 13.5 / 65 |
| 2 | 0 / 0 / 0 | 13 / 5 / 36.5 | 24.5 / 13 / 79.5 |
| 4 | 0 / 0 / 0 | **0 / 0 / 0** | 21.5 / 10 / 56 |

(Iron shortage / drought / mine disaster.) Four blockers with three jobs each fill the board's 12
places. With an earned limit, everyone starts with one job at a time and gets one more for each
delivery, up to three. A job that runs out in your hands takes one away. At none, you wait 30 days
for another chance. That costs honest players almost nothing. It keeps work flowing in all three
towns, though in the drought four blockers still halve it.

**Patient blockers are not solved.** In a separate check, four players who were always quickest,
delivered until they'd earned three jobs, and only then stopped, left the honest eight with a median
of 0, 12 and 44.5 deliveries. They have to do real work first, but they can still crowd others out.
Step 1 has to test this. Losing every earned place at the first job that runs out, or drawing lots for
jobs, are the first two things to try.

**A buying limit for each person stops being a limit.** These towns let a player buy a quarter of a
day's sellable stock. In the drought, eight friends each using that pushed the top food price from
7.4 to 9; with one limit they shared it stopped at 8.5. Hungry days rose from 466 to 630, or to 540
when shared. The other two towns are too erratic to tell the two apart: in the mine disaster, four
hoarders sharing a limit had the worse median. The reason to share the limit is that it then means
the same thing however many people join, not that it always wins.

**Helping can hurt, with one player or sixteen.** In the iron shortage, median hungry days are 6 with
nobody playing and 118 to 170 with anyone delivering. That is an old finding about today's engine, not
something shared worlds add ([RESULTS.md](RESULTS.md)), and it barely changes with more players.

These players are simple scripts. They don't talk, team up or found anything, so this says where
the limits are and not whether it's fun.

## 3. The world file

```toml
[player]
wallet = 600            # each player's starting coin, as now
max_buy_share = 0.25    # in a shared world, for all players together

[players]
places = 12             # most people who can ever join
max_jobs = 3            # most jobs one player can earn the right to hold at once
second_chance_days = 30 # the wait after losing the right to hold any
buy_share_each = 0.1    # most of a day's stock one player may buy, inside the shared limit
idle_post_days = 7      # a post is given back after this many days without any action by its holder
```

A shared world must set both buying limits. The shared one protects the town, and the one for each
person keeps a quick buyer from using it all up every morning.

**Starting coin comes from a fund.** Coin in a world is fixed on day 0, so the world begins with
`places × wallet` in an account called `newcomers`, and joining moves one wallet out of it. An id
gets a wallet once. Places aren't given back, so `places` is also the most free coin that
anyone can collect by joining under false names.

## 4. The engine

**Accounts.** A shared world has `player:<id>` for each player, and no plain `player`. Ids are
lowercase letters, digits and underscores, like other ids. `chance` is refused, because
[steering](STEERING.md) uses it. An id that the world names as a studio, game master or voting member
is refused unless the host says it's meant, because it would bring that power with it.

**The action log.** Each entry gains the id of who acted:

```json
{"tick": 14, "action": "buy", "args": {"good": "food", "qty": 5}, "player": "ada"}
```

Joining is an action too. An entry without `player` is the host's, or the one player's in a solo
world. An older engine refuses a shared save by itself, because it doesn't know `[players]`.

**Order.** Actions happen one at a time, in the order they arrive, and that order is what's saved.
Two people who want the same job: the first gets it and the second is told it's taken. This is
simple, and it favours the quick. The earned limit contains the damage. Drawing lots among everyone who asked
that day would be fairer across time zones, and can come later as a second way to hand out jobs.

**Dice.** Each player's trades draw from their own seeded stream. Then taking one player's
actions out of a replay doesn't reshuffle everybody else's luck.

**In Python**, a seat has the methods a simulation has today, for one player:

```python
ada, ben = sim.join("ada"), sim.join("ben")
ada.accept("C-0001")
ben.buy("food", 5)
sim.step()
```

**What has to change where one human was assumed:**

| Now | In a shared world |
|---|---|
| `take_post` doesn't check whether another player has the seat | Refused while somebody holds it. Each institution still has one player's post |
| Someone away keeps a post for good | It goes back to the deputy after `idle_post_days` |
| Caravans on the way have no owner | Each one records who ordered it |
| `abandon` doesn't check whose job it is | Only the person who took it can give it back, and doing so counts like letting it run out |
| The state hash leaves out who took a job | Shared worlds include the owners of jobs and caravans, so a changed owner can't pass a check |
| A job's `quote` counts goods the player already holds | Worked out for whoever is asking |
| `Simulation.player()` lists every accepted job and caravan, and the event log follows one purse | Both work per player |
| `player_has_post`, and the record of how a player's decisions turned out, mix up one holder and the next | Kept for each holder |
| A guild's price for a job depends on the player's reputation | Priced as for a stranger, since nobody knows who will take it. Reputation is still kept |
| "At most N institutions or guilds per player" counts the one player | Counts each player's own |
| A judge can't hear a case they have a stake in | The same, by account. It can't see that two players are friends, so rulings name the judge |
| A paper founded by a player won't check a rumour that a player started, to stop them earning from it | The rumour records who started it, and no player-founded paper checks one started by any player, because friends could share the profit |
| "What if the player hadn't helped?" replays | Ask about one player, or all of them |
| `by` in `propose`, `vote` and `press` is whatever the caller says | Filled in from who is acting. Only the host may speak for someone else, such as a guild that votes as a member |

`shock` stays with the host, and so does `press`, unless the world's `[steering]` lets that player
in.

**Leaving.** Version one has no `leave`. Somebody who stops playing is only idle: jobs lapse, posts
return and institutions run themselves. Their coin stays theirs, out of circulation. If that starts
to starve a long-lived world, the fix is to charge players the same upkeep on idle coin that
townspeople already pay, and it should be measured first.

## 5. Handing things over

Friends will want to pool goods for a big delivery, and people with two accounts will want to pour
one into the other. Both are a `give` action. It ships after the first version, switched on by the
world (`may_give = true`), with one rule: **you can only give what you've gained.** Everything a player
has, goods included at today's prices, minus what they started with, is the most they can give.

**Today's actions already offer a way round.** One account founds an institution whose charter pays
what's left to its founder. A second account gives it 600 coin with `support`. The first closes it and
walks away with both wallets. It was tried on today's engine, and it works. So from step 1, in a shared world, gifts
to an institution go to the town when it closes and never to its founder. Whatever it spent counts as
the founder's own money first, so gifts can't quietly pay the bills instead.

Smaller routes stay open, such as a rescuer's bonus or a wage for sitting in a friend's court.
An attacker script for each belongs in `experiments/stress/`. What limits them all is that joining
hands out at most `places` wallets, ever. The engine can make cheating visible and poorly paid.
Making sure one person has one id is the game's job.

## 6. The server

**Two kinds of key.** Today's password becomes the **host key**: it moves time, starts trouble,
restarts and adds players. Each player gets a **player key**, which can only act as that player and
read what they may see.

| Address | Who | What it does |
|---|---|---|
| `POST /v1/players` with `{"id": "ada"}` | host | Joins them and answers with their key, once |
| `POST /v1/players/ada/key` | host | A new key; the old one stops working |
| `GET /v1/players` | anyone | Ids, reputation, posts and what each has founded |
| `GET /v1/player`, `/v1/agenda`, `/v1/contracts`, `/v1/events`, and `POST /v1/actions` | player | As now, for the key's owner. The host adds `?as=ada` |
| `POST /v1/ready` | player | "I'm done for today" |

This serves both ways of using it. A studio's own server keeps the host key and adds `?as=`. A group
of friends on one network uses player keys directly.

Keys are random. Only their hashes are kept, in a file beside the save and never in it, because
saves get shared in bug reports. After a restart everyone joins again and gets a new key.

**When a day passes.** Either on the host's clock (`--day-every`), on the host's `step`, or with a new
`--when-ready 10`: the day ends once everyone who has acted or said they're done in the last 10 minutes of real
time says they're done. Only reading doesn't count, or a forgotten browser tab would hold everybody up. Somebody who wanders off stops holding the others up after that. If
nobody is there, the world waits. That suits friends taking turns; a world that should
live on while everybody sleeps uses the clock.

**Who sees what.**

| Everyone | Only that player and the host |
|---|---|
| Who took, delivered, gave back or missed a job | Coin and goods |
| Who founded, closed or rescued an institution, and who holds a post | What they bought, sold and ordered |
| Rulings and proposals | How they voted, except someone voting for a guild or town: those votes are public already |

Private means the server doesn't say it. Prices and stocks move when somebody buys, and everyone can
see those, so a careful observer can still guess at a big purchase.

**Events.** An event about somebody's action gains a `player` field. A player's key gets a list with
other people's private events left out, **numbered on its own**. So the promise in
[GAME_API.md](GAME_API.md) that `seq` has no gaps still holds, and a gap can't give away that somebody
was trading. `last_event` in `/v1/world` is counted the same way.

**Not on the open internet yet.** The connection isn't encrypted, and there's no limit on how often
somebody can call. Player keys make it reasonable for a house or a private network. A public world
still needs a game server in front.

## 7. Keeping a long world

The server writes the whole save after every action. Measured on one machine, a save with 1,000 actions
takes 5 ms to write, 10,000 takes 44 ms and 100,000 takes 540 ms, while a day of the world takes
about 5 ms. Twelve people doing twenty things a day pass 100,000 actions in 14 months of world time.

1. **A running file.** Each action and each day is added as one line to a file. The full save is written
   now and then. A crash loses at most the line being written.
2. **Snapshots.** Opening a save replays it from day 0. A stored copy of the state from a recent day would
   make opening fast. The full replay stays available as the proof that nobody edited it. This is
   the largest piece, and it can wait until worlds get old.

## 8. Order of work

Player-made guilds and votes on laws come first, because they touch the same code.

| Step | What | Done when |
|---|---|---|
| 1 | Accounts, `[players]`, joining, who acted, the job and buying limits, gifts at closing, the table in section 4 | Solo hashes are unchanged. A bot league of 12 replays to the same hash. Joining never changes a total. The blockers and hoarders from section 2 meet the real limits, and four blockers can't stop all work. Patient blockers are tested too, and the results published. Closing an institution never pays its founder somebody else's gift |
| 2 | Player keys, `?as=`, `--when-ready`, private events | A player key can't reach any host action, or see anything in the right-hand column above, in any answer |
| 3 | The running file | Writing one action takes the same time at 100,000 actions as at 100. A server killed mid-write reopens |
| 4 | `give`, with its attacker scripts | Results published, good or bad |
| 5 | Snapshots | A world of ten years opens in under a second and still verifies in full |

Afterwards this makes room for juries, elections, players posting quests, alt detection, and
[visitors from linked worlds](LINKED_WORLDS.md).

## 9. Left out on purpose

- **Chat, friends lists, names and avatars.** Games do these well already.
- **Fighting between players.** Not part of an economy engine.
- **Thousands of players.** One town can't feed them work. That takes regions (M34), and then a
  faster core.
