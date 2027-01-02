# Shared worlds: many players in one world

Status: the engine, the server, fast saving and giving things to each other work, and old
worlds open fast (all five steps in section 9). It covers M31.1 and leaves alt detection (the rest of M31)
for later.

```python
from questless import Simulation

sim = Simulation.from_scenario("scenarios/shared_town.toml")   # up to 12 players, 300 townspeople
ada, ben = sim.join("ada"), sim.join("ben")
ada.buy("food", 5)
sim.step(20)                                       # only the host can move time
ben.accept(sim.contracts("open")[0].id)
ada.events()                                       # Ada's own trades, never Ben's
sim.save("our-world.json")
```

**The goal:** several people live in the same town. Each has their own coin, goods, jobs, post and
vote. What one does, the others feel, because there is one market and one board of jobs.

A world without a `[players]` table is a solo world, with one account called `player`.

**Over HTTP**, for a game in any engine, start it with a password for the host:

```bash
QUESTLESS_TOKEN=pick-something-long questless serve shared_town --save our-world.json --when-ready 10
```

[GAME_API.md](GAME_API.md#several-players) says how to add players and what their keys can do.
`questless web` is still for solo worlds, and says so if you give it a shared one. The dashboard and the
starter game don't know about several players yet.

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

[`experiments/many_players.py`](../experiments/many_players.py) gives scripted players places in
the same world: 10 seeds, 120 days, three troubled towns of 100 people. All the
numbers are in [the results](../experiments/results/many_players.md). These are medians.

**A town runs out of jobs before it runs out of room.**

| Players | Jobs delivered: iron shortage | Drought | Mine disaster |
|---|---|---|---|
| 1 | 12 | 15 | 41.5 |
| 2 | 10.5 | 32 | 48.5 |
| 4 | 14.5 | 20 | 60 |
| 8 | 12.5 | 24 | 72 |
| 16 | 14.5 | 27.5 | 69 |

From one or two players in the first two towns, and eight in the third, more people mostly share the
same work. That is right for an economy where jobs come from real needs, and inventing jobs to keep
people busy would break the one promise Questless makes. So a shared world needs **more people in
it** or **more to do than jobs**: posts, institutions, guilds, votes and trade. For eight players,
a town of 400 instead of 100 offered 1 to 7 times as many deliveries, depending on the trouble.
The limit of 12 jobs on the board at once stayed the same in those bigger towns. `shared_town` raises
it along with its 300 people, and a league of 12 scripted players all find work there.

**One person can take every job, and a simple limit doesn't stop four.** The blockers here are
always quickest, take all they can and deliver nothing. Jobs delivered by eight honest players (iron
shortage / drought / mine disaster):

| Blockers | No limit | Three jobs at once | Earned | Earned, and taking turns |
|---|---|---|---|---|
| 0 | 14.5 / 19.5 / 75 | 14.5 / 19.5 / 75 | 13.5 / 17.5 / 80.5 | 12.5 / 24 / 72 |
| 1 | 0 / 0 / 0 | 17.5 / 9 / 67.5 | 20 / 13.5 / 64 | 19.5 / 16.5 / 65 |
| 2 | 0 / 0 / 0 | 13 / 5 / 37 | 24 / 13 / 79.5 | 26 / 13 / 66 |
| 4 | 0 / 0 / 0 | **0 / 0 / 0** | 21.5 / 10 / 56.5 | 22.5 / 10 / 53.5 |
| 4 patient | not run | 0 / 0 / 0 | **0** / 23 / 47 | 6.5 / 10 / 52 |

Four blockers with three jobs each fill the board's 12 places. So the engine has two rules:

- **You earn the right to hold more jobs.** Everyone starts with one at a time and gets one more for
  each delivery, up to three. A job that runs out in your hands, or that you give back, takes one
  away. At none, you wait 30 days for another chance.
- **Others go first.** On a job's first day on the board, only people who haven't taken a job in the
  last 20 days can have it. After that anyone can.

The second is there for patient blockers, who deliver honestly until they've earned three jobs and only
then stop. In the iron shortage they were quick enough to do all the honest work first and then
block the rest, and the other eight got nothing. Taking turns gave them some work in every run. It has
a price: in the drought the median with patient blockers fell from 23 to 10, though the worst run
went from none to 3. It also spreads work out. With eight honest players and no blockers, all eight found some,
instead of six or seven.

Patient blockers still cost the others a lot. Rules can make that slow and tiring. Removing
somebody who does it is up to whoever runs the world.

**A buying limit for each person stops being a limit.** These towns let a player buy a quarter of a
day's sellable stock. In the drought, eight friends each using that pushed the top food price from
7.4 to 9; with one limit they shared it stopped at 8.5. Hungry days rose from 466 to 614, or to 566
when shared. The other two towns are too erratic to tell the two apart: in the mine disaster, four
hoarders sharing a limit had the worse median. The reason to share the limit is that it then means
the same thing however many people join, not that it always wins.

**Helping can hurt, with one player or sixteen.** In the iron shortage, median hungry days are 6 with
nobody playing and 115 to 152 with anyone delivering. That is an old finding about the engine, not
something shared worlds add ([RESULTS.md](RESULTS.md)), and more players don't clearly change it.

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
turn_days = 20          # after taking a job, others get new ones first for this long; 0 turns it off
buy_share_each = 0.1    # most of a day's stock one player may buy, inside the shared limit
idle_post_days = 7      # a post is given back after this many days without any action by its holder
may_give = false        # whether players may give each other what they've gained (section 5)
```

Only `places` and `buy_share_each` are required. The other values here are the defaults.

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
is refused unless the host says it's meant (`with_role=True`), because it would bring that power with it.

**The action log.** Each entry gains the id of who acted:

```json
{"tick": 14, "action": "buy", "args": {"good": "food", "qty": 5}, "player": "ada"}
```

Joining is an action too. An entry without `player` is the host's, or the one player's in a solo
world. An older engine refuses a shared save by itself, because it doesn't know `[players]`.

**Order.** Actions happen one at a time, in the order they arrive, and that order is what's saved.
Two people who want the same job: the first gets it and the second is told it's taken. This is
simple, and it favours the quick. The two rules in section 2 contain that, and taking turns helps people
in other time zones too.

**Dice.** Each player's trades draw from their own seeded stream. Then taking one player's
actions out of a replay doesn't reshuffle everybody else's luck.

**In Python**, `sim.join("ada")` gives Ada's seat, and `sim.seat("ada")` gives it again later. A seat has
the methods a simulation has. `player()`, `agenda()`, `quote()` and `events()` show what belongs to
that player. `step()`, `save()` and other people's seats are refused. `sim.players()` lists what
everyone may know about everyone.

**Where one human was assumed:**

| In a solo world | In a shared world |
|---|---|
| One player takes a post | Refused while somebody else holds it. Each institution still has one player's post |
| Someone away keeps a post for good | It goes back to the deputy after `idle_post_days` without an action. Saying you're done for the day counts, so a judge with no cases can keep it |
| Caravans on the way have no owner | Each one records who ordered it |
| An accepted job can only be the player's | Only the person who took it can deliver it or give it back, and giving it back counts like letting it run out |
| The state hash leaves out who took a job | Shared worlds include the owners of jobs and caravans, so a changed owner can't pass a check |
| A job's `quote` counts goods the player already holds | Worked out for whoever is asking |
| `Simulation.player()` lists every accepted job and caravan, and the event log follows one purse | Both work per player |
| `post_record` covers the one player | Kept for each holder |
| A guild's price for a job depends on the player's reputation | Priced as for a stranger, since nobody knows who will take it. Reputation is still kept |
| "At most N institutions or guilds per player" counts the one player | Counts each player's own |
| A judge can't hear a case they have a stake in | The same, by account. It can't see that two players are friends, so rulings name the judge |
| A paper founded by a player won't check a rumour that a player started, to stop them earning from it | The same, whoever started it, because friends could share the profit |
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
one into the other. Both are a `give` action, which a world has to switch on (`may_give = true`):

```python
ada.give("ben", "coin", 50)
ada.give("ben", "food", 10)
```

**You can only give what you've gained.** After a gift, of coin or goods, you must still hold at least your
starting coin. `player()["may_give"]` says how much coin that leaves. Goods don't count towards it: our first
version counted them, and accounts could then keep goods nobody would buy and pass their free coin on.
Somebody whose gains are all in goods has to sell some first. Everybody can see who gave what to whom, so
favours to a judge and accounts that feed each other show.

[`experiments/giving.py`](../experiments/giving.py) puts four honest players beside one person with several
accounts (10 seeds, 120 days, medians; [all results](../experiments/results/giving.md)):

| Coin the person's first account ends with | Iron shortage | Drought | Mine disaster |
|---|---|---|---|
| One account | 764 | 1,042 | 2,040 |
| Three more that join, give all they can and stop, if anything could be given | 2,564 | 2,842 | 3,840 |
| The same, with this rule | 764 | 1,042 | 2,040 |
| Three more that do jobs every day and give all they can, with this rule | 821 | 1,340 | 2,820 |
| Three more that only trade and give all they can, with this rule | 1,344 | 724 | 2,525 |

- **Joining under more names and stopping is worth nothing.** The free coin can't be passed on.
- **Working or trading under more names can still pay.** The first account ended with up to 38% more when three
  others did jobs, and up to 76% more when they traded. These are simple scripts, and a better trader would
  gain more. One extra worker gained nothing, and one extra trader up to 23%.
- **The others pay for it.** With three extra workers, the honest four delivered 10 jobs in the drought instead
  of 20.5. With three extra traders, hungry days in the iron shortage went from 140 to 380. Both happen without
  giving too, because they come from having more accounts, but giving puts the gains in one purse.
- **Limits for each person count accounts.** Somebody with three accounts can buy three times
  `buy_share_each` and collect it in one, up to the limit everybody shares. The same goes for jobs.

So leave `may_give` off where strangers play, unless your game makes sure one person has one id.

**There was already a way round.** One account founds an institution whose charter pays
what's left to its founder. A second account gives it 600 coin with `support`. The first closes it and
walks away with both wallets. That worked when it was tried. So now what's left of other people's gifts to an
institution goes to the town when it closes and never to its founder. Whatever it spent counts as
the founder's own money first, so gifts can't quietly pay the bills instead.

Gifts don't repay a founder's own rescue either, and at closing other rescuers are repaid before a founder is. A post was a second way round: a charter can promise
any wage, so one friend could pay another a whole purse for one day's work. In a shared world a post pays
a player a guard's wage at most, and nothing from an institution they founded. The deputy keeps the rest.

Smaller routes stay open, such as a rescuer's bonus or a guard's wage for sitting in a friend's court.
Scripts that attack those are still to be written. What limits them all is that joining
hands out at most `places` wallets, ever. The engine can make cheating visible and poorly paid.
Making sure one person has one id is the game's job.

## 6. The server

**Two kinds of key.** The server's password is the **host key**: it moves time, starts trouble,
restarts and adds players. Without one the server makes one up and prints it, because otherwise anybody could
become the host by leaving their key out. Each player gets a **player key**, which can only act as that player and
read what they may see.

| Address | Who | What it does |
|---|---|---|
| `POST /v1/players` with `{"id": "ada"}` | host | Joins them and answers with their key, once |
| `POST /v1/players/ada/key` | host | A new key; the old one stops working |
| `GET /v1/players` | anyone with a key | Ids, reputation, posts and what each has founded |
| `GET /v1/player`, `/v1/agenda`, `/v1/contracts`, `/v1/events`, and `POST /v1/actions` | player | As now, for the key's owner. The host adds `?as=ada` |
| `POST /v1/ready` | player | "I'm done for today". It counts as an action, so a judge with no cases keeps their post |

This serves both ways of using it. A studio's own server keeps the host key and adds `?as=`. A group
of friends on one network uses player keys directly.

Keys are random. Only their hashes are kept, in a file beside the save and never in it, because
saves get shared in bug reports. After `/v1/restart` everyone joins again and gets a new key. Stopping and
starting the server keeps them.

**When a day passes.** Either on the host's clock (`--day-every`), on the host's `step`, or with a new
`--when-ready 10`: the day ends once everyone who has acted or said they're done in the last 10 minutes of real
time says they're done. Only reading doesn't count, or a forgotten browser tab would hold everybody up. Acting again takes back being done. Somebody who wanders off stops holding the others up after that. If
nobody is there, the world waits. After the server has been stopped, everyone who has joined gets the full 10 minutes to come back. The host can always end the day, which also helps when somebody never says they're done. That suits friends taking turns. It also means one of them can run through many days while the
others sleep, and their jobs and posts run out as usual. A world that should be fair to people who are away, or
live on while everybody sleeps uses the clock.

**Who sees what.**

| Everyone | Only that player and the host |
|---|---|
| Who took, delivered, gave back or missed a job, and who gave what to whom | Coin and goods |
| Who founded, closed, rescued or gave coin to an institution and how much, and who holds a post | What they bought, sold and ordered |
| Rulings and proposals | How they voted, except someone voting for a guild or town: those votes are public already |
| In a [realm](REALMS.md): who is in town | Where they went or came from, and what they took |

Private means the server doesn't say it. Prices, stocks and the townspeople's purses move when somebody buys, and
votes are counted in the open, so a careful observer can still see that something was bought or that a vote came
in. No answer says who did it, but with `--when-ready` the others can often work it out: they
see who the day is `waiting_for`, and somebody shows up there the moment they act after being away or after
saying they're done.

**Events.** An event about somebody's action gains a `player` field. A player's key gets a list with
other people's private events left out, **numbered on its own**. So the promise in
[GAME_API.md](GAME_API.md) that `seq` has no gaps still holds, and a gap can't give away that somebody
was trading. `last_event` in `/v1/world` is counted the same way.

**Not on the open internet yet.** The connection isn't encrypted, and there's no limit on how often
somebody can call. Player keys make it reasonable for a house or a private network. A public world
still needs a game server in front.

## 7. Keeping a long world

Writing a whole save takes longer the more has happened in it. Measured on one machine, 10,000 actions
take 41 ms and 100,000 take 512 ms, while a day of the world takes about 10 ms. Twelve people doing twenty things a day
pass 100,000 actions in 14 months of world time.

1. **A running file** (done). The server writes the whole save when it starts and stops. In between, each
   change adds one line to a file beside it, ending in `.running`, which takes about 2 ms after 100 actions and after
   100,000. If the program crashes, at most the line being written is lost. A power cut can lose the last few,
   because the server doesn't wait for the disk after each one. If it leaves a hole in the middle, the save says
   from which line and which day. If something else changes either file while the server runs, the next
   change writes everything again. If the save was replaced and nothing has happened since, stopping the server
   leaves the new one alone. Every line has the world's state hash, so opening the
   save still proves that nothing was changed or left out.
2. **Snapshots** (done). Opening a save replays it from day 0, which took a server 131 seconds for a ten-year
   `shared_town` with one player. A copy of the world from a recent day, in a file beside the save ending in `.snapshot`,
   brings that to half a second, because only the days since are replayed. The server writes one when it stops and every 30
   days, once a world is 100 days old. It takes about half a second and 1 MB at ten years.
   In Python it's `sim.save(path, quick=True)` and `Simulation.load(path, quick=True)`.

   The copy is a shortcut, never the record. One that is damaged, belongs to another save or comes from another version
   of the engine is ignored, and the save is replayed in full. Whoever can write the file can change the world in it, so
   `Simulation.load(path)` and `questless replay` never read it: they replay from day 0, and that is still the proof
   that nobody edited a save. A copy is a Python pickle. The reader accepts only the engine's own data classes, so that
   a harmful one can't name anything that runs code, but a copy is still only for the computer that made it: don't
   open one from somebody you don't trust.

## 8. Signing what you do

A player key goes to the server with every request, so whoever runs the server can use it, and so can anybody
who runs a copy of the world and is shown it. With `?as=` the host doesn't even need it. That is right for a
game with its own server. It is a lot of trust in a world that is open, linked to others or carried on by
somebody new.

So a player can **sign what they do**. Their device makes two halves of a key, keeps the secret one and shows the
world the public one. From then on nobody else can act as them, whoever asks. Anything they do needs their signature:

- Each signature is kept in the history with the action. Every replay, `questless ark check` included, checks them
  all again, so an action can't be made up or changed, or taken out from between two others, by editing the save.
- Each one is for one action, on one day, and names the one before it, so it works once. When somebody new takes a
  copy on (`hand_over`), the copy and the original take different signatures from then on.
- `ready` needs none. It only says that somebody is there.

It's the player's choice, and nothing changes for those who don't. This is all a browser needs. It has to be a recent
one, and browsers only offer this on `https://` and `localhost` pages:

```js
const hex = (bytes) => [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, "0")).join("")
const bytes = (text) => new TextEncoder().encode(text)
const hash = async (text) => hex(await crypto.subtle.digest("SHA-256", bytes(text)))

async function newPlayer(world, id) {  // the `name` in /v1/world, and the player's id
  // false: the secret half can't be read, only used. Keep the pair in IndexedDB.
  const keys = await crypto.subtle.generateKey("Ed25519", false, ["sign", "verify"])
  const key = hex(await crypto.subtle.exportKey("raw", keys.publicKey))
  const fresh = hex(crypto.getRandomValues(new Uint8Array(16)))
  let chain = await hash(`questless-signing/1\n${id}\n${key}\n${fresh}\n${world}`)
  return {
    // POST each of these to /v1/actions. This one comes first.
    signWith: () => ({ action: "sign_with", args: { public: key, fresh } }),
    async sign(day, action, args) {
      const text = JSON.stringify({ player: id, day, chain, action, args })
      const signature = hex(await crypto.subtle.sign("Ed25519", keys.privateKey, bytes(text)))
      return { signed: { text, signature } }
    },
    // Call this once the server has taken it.
    async taken(signed) { chain = await hash(signed.text) },
  }
}
```

`GET /v1/player` has `signing`, with the `public` key and the `chain` as the server has them, and
`GET /v1/players` says who `signs`. A game should work the chain out itself, as above, and warn the player if the
server's is different. A server that shows another one may be asking for a signature to use in another copy
of the world. After a handover it is the SHA-256 of these lines: `handed over`, the old chain, the
date (`since`), the `origin` and the `keeper`, all from the `hand_over` action. `/v1/promise` has them too.

**Changing a key** is `sign_with` again with a new `fresh`, signed with the old one. **A lost key** can only be given
up by whoever runs the world (`unlock`, with a reason), since nobody else can tell it's them. Everybody is told (`player.unlocked`),
and it stays in the history, because from there on the host could act for them again. So a host can still turn
signing off, but not in secret.

**In a world of several towns** one key counts in all of them and on the road. Setting off is signed as the action
`travel`, with the same `to`, `goods` and `coin` as `POST /v1/travel`, and sent to `/v1/actions` like the rest. The
`world` for the first chain is the `name` in `/v1/realm`, not the town's, and `signing` is also in the `journey` there, so a
player on the road can sign too. An action counts in the town the player is in.

**What it doesn't do:**

- It doesn't make a host pass anything on. They can ignore what you sent, or hold it back until the day ends. They can
  also say it was refused and use it later that day. If you then sign something else, they can pick which of the two
  counts, so sign again only what you'd still want. The host also still decides when days pass and what the world's
  troubles are, within the world's own rules.
- The host still records things about you, such as that you took a copy, or that you run the world now.
- Until a handover, a copy takes the same signatures as the original. A world without a `[promise]` has no handovers.
  In the same way somebody can make another world with the same name, give somebody your id, and show it what you signed
  here on the same day.
- It can't stop a host from starting again from an old save, or from a history in which you never signed. Write
  down [seals](OUTLIVING.md) for that.
- A game that holds the secret half for its players, or serves the page that makes it, could still misuse it.

Checking a signature takes about 3 ms, so opening a save in full takes 5 minutes more for every 100,000 signed
actions. The copy in section 7 skips those before it. In Python, `questless.signing` makes and checks signatures
without any other package. It is fine for tests and bots, but the time it takes to sign depends on the secret
key, so a game should use its platform's own.

## 9. Order of work

| Step | What | Done when |
|---|---|---|
| 1, **done** | Accounts, `[players]`, joining, who acted, the job and buying limits, gifts at closing, the table in section 4 | Solo hashes are unchanged. A league of 12 replays to the same hash. Joining never changes a total. Blockers, patient ones included, can't stop all work |
| 2, **done** | Player keys, `?as=`, `--when-ready`, private events | A player key can't reach any host action, or see anything in the right-hand column above, in any answer |
| 3, **done** | The running file | Writing one action takes the same time at 100,000 actions as at 100. A server killed mid-write reopens |
| 4, **done** | `give`, with its attacker scripts | Results published, good or bad |
| 5, **done** | Snapshots | A world of ten years opens in under a second and still verifies in full |

Afterwards this makes room for juries, elections, players posting quests, alt detection, and
[visitors from linked worlds](LINKED_WORLDS.md).

## 10. Left out on purpose

- **Chat, friends lists, names and avatars.** Games do these well already.
- **Fighting between players.** Not part of an economy engine.
- **Thousands of players.** One town can't feed them work. That takes regions (M34), and then a
  faster core.
