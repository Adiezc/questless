# Connect a game

`questless serve` runs a world and lets a game talk to it with ordinary web requests and JSON.
Anything that can make a web request can use it: a web page, Godot, Unity, Unreal, or a script.

```bash
questless new my-world && cd my-world
questless serve                          # http://localhost:8777
```

The starter's [`game.js`](../src/questless/starter/game/game.js) is a complete example in about 300
lines. It is a trading game: you take jobs, find the goods and get paid.

**What it's for:** a prototype, a jam game, a single-player game, or [several players](#several-players)
on a network you trust. In a solo world, whoever can call the server controls it, time included. Neither
kind is something to put on the internet for players to call. In an online game, your own server would sit in
between.

## Five requests make a game

```bash
W=http://localhost:8777/v1
J='Content-Type: application/json'

curl $W/world                                                 # the day, prices, people in need
curl -X POST -H "$J" -d '{"days": 10}' $W/step                # let ten days pass
curl "$W/contracts?status=open"                               # who needs help, and what they pay
curl -X POST -H "$J" -d '{"action": "accept", "args": {"contract_id": "C-0001"}}' $W/actions
curl $W/events                                                # everything that has happened
```

The words "contract", "job" and "quest" all mean the same thing here.

## Asking

| Address | Answer |
|---|---|
| `GET /v1/world` | Name, day, goods and prices, places, guilds, institutions, troubles so far, how many people go without, whose work it's built from (`credits`), and the words this world uses (`labels`) |
| `GET /v1/player` | Coin, goods, caravans on the way, accepted jobs, reputation with each guild, and the coin they `started_with` |
| `GET /v1/contracts` | Every job. `?status=` narrows it to `open`, `accepted`, `fulfilled`, `expired` or `cancelled` |
| `GET /v1/contracts/C-0001` | One job, with `why` (the reasons it exists, root cause first), a one-paragraph `summary`, and the jobs it came from (`ancestors`) or led to (`children`) |
| `GET /v1/people`, `GET /v1/people/npc_003` | Everyone, or one person: job, coin, goods, hunger and needs. In a world with [`[theft]`](QUESTS.md#investigate-a-theft), what they have and need is `null` |
| `GET /v1/story` | In a world with a [story desk](STORY_DESK.md): what the storyteller has started, why, and the jobs that name it |
| `GET /v1/steering` | [Who decides what happens](STEERING.md) to this world, in words (`who`) and as `rules`, and every proposal with its votes. Where players [vote on taxes and laws](STEERING.md#votes-on-taxes-and-laws): each rule they can change (`rules_by_vote`), the changes so far (`rule_changes`), the [`laws` with an aim](STEERING.md#laws-that-say-what-theyre-for) and how each is doing, and the `rights` no vote can remove |
| `GET /v1/promise` | What players [were promised](OUTLIVING.md) if whoever runs the world stops: in words (`text`) and as settings, how it stands, whether `you_may_copy` the world today, the day each player last took a copy (`copies`), and in a shared world a `seal` to write down |
| `GET /v1/ark` | The whole world as one file, for those its promise lets have it. The only answer that isn't JSON. Not in a page made by `questless web` |
| `GET /v1/appeals` | Every institution that has asked for help: how much is `left` to give, when it expects to fail, and `why` ([INSTITUTIONS.md](INSTITUTIONS.md)) |
| `GET /v1/agenda` | What is waiting today in the post the player holds: the facts, the choices, and what the usual rule would do, and what they have `decided` so far. Empty without a post |
| `GET /v1/port` | In a world with a [port](LINKED_WORLDS.md): its limits, how far the price brake is on for each good, and how every link to another world stands. The host also sees how the `post` is doing |
| `GET /v1/quote?good=food&qty=10` | What that would cost today at the `market` and by `caravan`; `null` where it can't be had |
| `GET /v1/events?since=14` | What happened after event 14 (see below) |

A job's `quote` is the cheapest way to fill it today and the profit that leaves, or `null` if there's
no way to do it in time. A job can be delivered on any day before its `deadline`, not on that day.

`closes` in `/v1/world` is the last real day the world will run, once an end is announced, and `null` until then. Show
it to players.

`days` in `/v1/world` is how long the author meant the world to last. It doesn't stop then.

Troubles are listed only once they've started, and nothing says how long they'll last. The world
file's `description` and `seed` aren't given out either, because they can give the plot away. The world's `name` is shown, so don't call it
"Mine Disaster" if that's meant to be a surprise. `credits` also names every piece a world uses from
day 0, so give a surprise crisis a neutral credit name.

## Doing

`POST /v1/actions` with `{"action": ..., "args": {...}}`. The answer has the action's `result`, the
`day` and the `player` afterwards.
If the server can't write its save, because the disk is full for example, the answer also has `"saved": false`, and
so does `/v1/step`. The action counts, but it would be lost if the computer went down now. The server tries again at the
next change and when it stops. `saved` in `/v1/world` and `/v1/realm` says how it stands at any time (`null` without
`--save`), so a game can warn its players.

| Action | Arguments | Result |
|---|---|---|
| `accept`, `deliver`, `abandon` | `contract_id` | The job's id |
| `buy`, `sell` | `good`, `qty` | How many changed hands, which can be fewer than you asked |
| `caravan` | `good`, `qty` | The day it arrives |
| `guard` | `contract_id`, `hands` | How many can set out as things stand. For a [guard job](QUESTS.md#guard-the-road), which shows its `progress`: `hands`, `kept` and more. It is finished when enough goods are safe, so `deliver` only ends it early |
| `look_into` | `contract_id`, `lead` | What is true of the thief, for an [investigation](QUESTS.md#investigate-a-theft). `lead` is `trade`, `hunger`, `market`, `tools` or `name`, one a day. `GET /v1/contracts/C-0001` lists the `suspects` left |
| `propose_toll` | `contract_id`, `toll` | Whether the `crew` and the `owners` would live with that many coin a day, for a [truce job](QUESTS.md#broker-a-truce). One a day. If both would, the truce begins, and it pays by itself when it ends |
| `accuse` | `contract_id`, `npc_id` | Whether it was them. Ends the investigation |
| `give` | `to` (a player's id), `what` (`coin` or a good), `qty` | How many were given. For a [shared world](#several-players) with `may_give`, where `/v1/player` says how much coin you `may_give` |
| `shock` | `effect`, `factor`, `duration`, `name`, `site` for `site_output`, and `good` for `hoarding`. `factor` is from 0 to 1,000,000, or above 1 and at most 10 for `hoarding` | Its name |
| `press` | `pressure`, `days`, `why` and optionally `strength` | The pressure. For a world with a [story desk](STORY_DESK.md), where `shock` is refused. In a world that [says who steers it](STEERING.md), add `by`, and for a campaign's d20 roll, `check` |
| `propose` | `by`, `pressure`, `days`, `why` and optionally `strength` | The proposal's id. For a world [steered by votes](STEERING.md) |
| `propose_rule` | `by`, `rule`, `value`, `why`, and for a law that ends by itself `aim` and `days` | The proposal's id. For a world whose players [vote on taxes and laws](STEERING.md#votes-on-taxes-and-laws) |
| `change_rule` | `proposal` | The rule. The world does this by itself when the closing day runs, so a game never needs to |
| `vote` | `by`, `proposal`, `yes` (`true` or `false`) | The proposal's id. Voting again replaces your vote |
| `found` | `institution_id`, `charter` ([INSTITUTIONS.md](INSTITUTIONS.md)) | Its id |
| `found_guild` | `guild_id`, `charter` ([GUILDS.md](GUILDS.md)) | Its id |
| `run_guild` | `guild_id`, and any of `dues_rate` and the settings in [GUILDS.md](GUILDS.md) | Its id |
| `close_guild` | `guild_id` | Its id |
| `support` | `institution_id`, `coin` | Its id |
| `rescue` | `appeal_id`, `coin` | The coin it still needs |
| `close` | `institution_id` | Its id |
| `take_post` | `institution_id` | The job's title |
| `leave_post` | none | The institution's id |
| `decide` | `question` (an `id` from the agenda), `choice`, and for a case optionally `pay_now` and `days` | The choice |

`shock` is how your game reaches into the world. If players lose a battle at the mine, cut its
output, and the shortage and the jobs follow:

```json
{"action": "shock", "args": {"effect": "site_output", "site": "mine", "factor": 0.3,
                             "duration": 10, "name": "Dragon at the mine"}}
```

| Address | What it does |
|---|---|
| `POST /v1/step` with `{"days": 1}` | Lets days pass, up to 365 at once. Answers with the new `day` and the ids of jobs `posted` |
| `POST /v1/restart` with `{}` | Starts the same world again from day 0. With `--save`, the old save is kept beside it, ending in `.old`. Refused in a shared world with a promise once somebody has joined |
| `POST /v1/promise/check-in`, `/end`, `/stay`, `/hand-over` | In a world with a [promise](OUTLIVING.md#if-you-run-a-world): a sign of life, an end announced (`last`, `why`) or called off, or a new keeper (`keeper`, `why`). In a shared world, only with the host's key |
| `POST /v1/links/harbour` with `{"goods": ["food", "tools"]}` | In a world with a port: opens a link to the world called `harbour`. Add the `key` its owner gave you, or pass on the one in the answer, which can't be read again. `url` says where their server is. Without `goods`, it changes the key or the `url` of a link that's there. Only for the host ([how to](LINKED_WORLDS.md#on-two-computers)) |
| `POST /v1/letters` | For partner worlds' servers. It needs no token: the letter is signed |

## Several players

A [shared world](SHARED_WORLDS.md) such as `shared_town` has a host and players, and every request needs a
key, sent as `Authorization: Bearer ...`. The host's key is `QUESTLESS_TOKEN`, or one the server makes
and prints. The host adds each player and passes them their key:

```bash
H='Authorization: Bearer pick-something-long'
curl -X POST -H "$J" -H "$H" -d '{"id": "ada"}' $W/players      # {"id": "ada", "key": "..."}
```

| Address | Whose key | What it does |
|---|---|---|
| `POST /v1/players` with `{"id": "ada"}` | host | Adds a player. Their key is in the answer and can't be read again. Add `"with_role": true` if `[steering]` gives that id a part |
| `POST /v1/players/ada/key` with `{}` | host | A new key for them. The old one stops working |
| `GET /v1/players` | any | Everyone, or in a [realm](#several-towns) those who have been to that town: jobs, reputation, post, what they founded, and whether they're `ready`. Never their coin or goods. The host also sees the day each was `last_seen` |
| `POST /v1/ready` with `{"day": 5}` | player | "I'm done for today". `day` is optional, and the answer is 409 if that day has ended, so asking twice can't skip a day. Answers with the `day` and, with `--when-ready`, who it's `waiting_for` |

- **With a player's key**, every other address answers for that player, and actions are theirs. `by` is
  filled in. `/v1/step`, `/v1/restart` and anything as somebody else answer 403.
- **With the host's key**, add `?as=ada` to ask or act for a player. That is the way for a game with its own
  server: keep the host's key there and never send it to players.
- **`/v1/world`** also has `you` (the player, or `null` for the host), how many `players` have joined and how
  many `places` there are.
- **A job** also has `taken_by`. An event about somebody's action has a `player`, and `player.joined`
  announces each new one. Other people's trades and caravans are left out of a player's events, which are
  numbered on their own.
- **Players can sign what they do**, so that nobody can act as them, the host included: `sign_with` once, then
  `POST /v1/actions` with `{"signed": {"text": "...", "signature": "..."}}`. The code for a browser is in
  [SHARED_WORLDS.md](SHARED_WORLDS.md#8-signing-what-you-do). If somebody loses the key they sign with, the host sends
  `unlock` with `who` and `why`.
- **Keys are kept beside the save**, scrambled, in a file ending in `.keys`. Without `--save` they last until
  the server stops. After `/v1/restart` everyone joins again; stopping and starting the server keeps the keys.

## Several towns

`questless serve` also runs a [realm](REALMS.md), such as `three_valleys` for one player or `shared_valleys` for
several. Every address above works. The ones about a town answer for the one the player is in, and say which that is
in `/v1/world` and `/v1/player` (`town`). Two more addresses join them up:

```bash
curl $W/realm                                                 # the towns, the roads, and where you are
curl -X POST -H "$J" -d '{"to": "stonepit", "goods": {"food": 5}, "coin": 200}' $W/travel
```

| Address | What it does |
|---|---|
| `GET /v1/realm` | The `towns`, the `roads` between them (`days`, and whether each is `open` today), the most units somebody `may_carry`, and your `journey`: the `town` you are in, or where you're going `to` and when it `arrives`, what is `with_you` and what you left `elsewhere`. In a shared realm also the `players`, and for the host the `town` each is in. With [wilds](REALMS.md#the-wilds), only the part of the map the player knows, and `unknown` says how many more towns there are |
| `POST /v1/travel` with `{"to": "stonepit"}` | Sets off, with `goods` if you like, and with all your coin unless `coin` says how much. Answers with the day it `arrives` |

- **Add `?town=harrow`** to look at another town the player has been to, such as at the jobs they hold there. One
  they have never seen answers 404. They can act only where they are.
  A town that [sleeps](REALMS.md#sleeping-towns) answers as it was when it stopped, with that `day` and `asleep_since`.
- **On the road** a player is in no town, so anything about a town needs `?town=`, and actions answer 409 (`sign_with` is the one that works). The road
  map, events and `/v1/ready` still work. With `--when-ready` the day waits for travellers too.
- **With the host's key**, say which town (`?town=`) or which player (`?as=`).
- **Players can [sign what they do](SHARED_WORLDS.md#8-signing-what-you-do)** here too. `sign_with` and `unlock` count in every
  town. Whoever signs must sign `travel` as well, and sends it to `/v1/actions`. `journey` in `/v1/realm` has the `signing`.
- **Each event has a `town`**, or `null` for news of the whole realm. A player's list has the past of the town where
  everybody starts, and of the others what happened since they first got there.
- **In a realm for one player** whoever calls the server runs it, so every town answers and every event is listed from
  the start.
- **`/v1/step`** answers with `posted` as a list of ids for each town, because two towns can use the same id.
  A town of the wilds that was made meanwhile lists the quests open there.

## When something is refused

The answer has a 4xx status and says why, in words you can show a player (except a refused `press`, which can say how
many points the storyteller has left):

```json
{"error": {"code": "not_allowed", "message": "C-0001 needs 31 iron_ore; you have 0"}}
```

| Status | `code` | Meaning |
|---|---|---|
| 409 | `not_allowed` | The world's rules say no. Nothing changed. |
| 400, 411, 413, 415 | `bad_request` | The request is malformed. A POST needs `Content-Type: application/json`. |
| 401, 403 | `unauthorized`, `forbidden` | Wrong token or key, or a wrong host name, or something only the host may do |
| 404 | `not_found` | No such address, job, person or good |
| 501 | none | Only GET and POST are understood |
| 503 | `internal` | To a partner's letter while the world can't be saved. Their server tries again later |
| 500 | `internal` | A bug in Questless, or in a shared world a problem writing the keys, which the message says. The terminal running it says more; please report a bug. |

## Events

Events are the way to notice things without comparing answers. Remember the last `seq` you've seen
and ask for what came after it:

```json
{"format": "questless-events/1", "run": "15f5100d", "events": [
  {"seq": 14, "day": 9, "type": "contract.posted", "subject": "C-0001",
   "text": "Blacksmiths Guild: 8 of 8 members who use iron ore cannot get it; deliver 31 iron ore.",
   "data": {"kind": "guild_supply", "good": "iron_ore", "qty": 31, "reward": 403, "deadline": 19}}
]}
```

- `seq` counts up from 1 with no gaps, and `day` never goes down.
- `run` changes when numbering starts again: after a restart, or when `questless serve` is started
  again. If it isn't the one you remember, ask again from 0. A world resumed from a save has the same
  events with the same numbers.
- `text` is a sentence for people, and its wording may change. Use `type` and `data` in code.

| `type` | `subject` | `data` |
|---|---|---|
| `day.ended` | none | `prices`, `hungry` (how many people go without) |
| `contract.posted`, `contract.accepted`, `contract.abandoned`, `contract.expired`, `contract.withdrawn` | the job | `kind`, `good`, `qty`, `reward`, `deadline` |
| `theft` | who was robbed, in a world with `[theft]` | `good`, `qty` |
| `contract.delivered` | the job | the same, with `paid` and `delivered`, which can be less than posted for a hauling job. |
| `shock.started`, `shock.ended` | the place, or none for the roads and for hoarding | `name`, `effect`, `factor` (and the good, for hoarding) |
| `rule.changed` | the rule, such as `town.market_tax` | `before`, `after`, `proposal`, and `until` for a law that ends |
| `law.ended` | the rule | `proposal`, `status` (`ended` or `replaced`), `became` (what the rule is now), `aim`, `before`, `during`, `reached` |
| `link.opened`, `link.paused`, `link.resumed`, `link.frozen`, `link.closed`, `link.trusted`, `link.settled` | the partner world | none ([LINKED_WORLDS.md](LINKED_WORLDS.md)) |
| `link.retold` | the partner world | `was`, `now`: two [seals](LINKED_WORLDS.md#they-keep-proof-of-each-others-past) that don't follow from each other |
| `link.sent`, `link.arrived` | the partner world | `goods`: units of each that set off or came |
| `world.closing` | none | `last` (the last real day, such as `2032-05-01`), `why`. Again if the date is put off |
| `world.stays` | none | none: it isn't closing after all |
| `world.handed_over` | none | `keeper`, `since` |
| `player.bought`, `player.sold` | the good | `qty`, `coin` (after tax when selling) |
| `player.gave` | the good, or `coin` | `to`, `qty`. In a shared world, everyone sees it |
| `player.left`, `player.arrived` | the other town | `load`. Only in a [realm](#several-towns). Private |
| `caravan.ordered` | the good | `qty`, `coin`, `arrives` |
| `caravan.arrived` | the good | `qty` |
| `guild.founded`, `guild.changed`, `guild.closed` | the guild, when a player founds, changes or closes one | its terms, except when closed |
| `institution.*` | the institution | depends on what happened: `opened`, `run`, `refused`, `ruling` (`ruling_by` when a player was the judge), `raided`, `failed` and others |

When people are `hoarding`, the shock's `data` also has a `good`.
A finished [guard job](QUESTS.md#guard-the-road) has `kept` in place of `delivered`, and can end
when a day does. A solved [investigation](QUESTS.md#investigate-a-theft) has `named`, the person who did it. One
that ended with the wrong name is `contract.expired`, with `accused`. A finished [truce](QUESTS.md#broker-a-truce) has
`toll`, `held` (days) and `saved` (coin).

In Python, `Simulation.events()` gives the same list without a server. In a
[shared world](SHARED_WORLDS.md), `sim.seat("ada").events()` leaves out other people's trades.

**What stays the same.** Within `questless-events/1` and `questless-api/1`, fields and event types
may be added but not removed, renamed or given another meaning. So ignore what you don't recognise.
A change that breaks this gets a new number.

## Running it

| Option | What it does |
|---|---|
| `questless serve station` | A built-in world by name, or a path. The default is `world.toml` in this folder. |
| `--save my-save.json` | Saves the world after every change and resumes from it. Only one server at a time can run a save: a second says so and stops. An empty file ending in `.lock` is how they tell. It stays there and is harmless, but don't delete it while a server runs. While the server runs, the newest changes are in a second file beside it, ending in `.running`. If that file is there, copy both. A stopped server leaves the save; one that was killed leaves both, and carries on from them. A save keeps the rules it started with, so later changes to the world file don't reach it. Once a world is 100 days old there is also a copy of it, ending in `.snapshot`, so that the server opens it in under a second, or one or two with several towns. You can delete that file or leave it behind: the save alone is enough, and then opens by replaying from day 0, which can take ten seconds or more for each simulated year. Don't use a `.snapshot` from somebody else: delete it, and the save alone will do. The server doesn't show these files, even in the game's folder. |
| `--day-every 60` | A day passes every 60 seconds, and `/v1/step` is refused. |
| `--when-ready 10` | In a [shared world](#several-players): the day ends once everyone who did something in the last 10 minutes says they're done. Only looking doesn't count. One person playing while the others are away can end day after day. Not together with `--day-every`. |
| `--game folder` | Serves a web game from that folder. The default is `game/` beside the world file. |
| `--allow-origin http://localhost:5173` | Lets a web game served from another address connect, such as a development server. |
| `--port`, `--host` | Where to listen. The default is port 8777 on this computer only. |

**Other devices.** To play on a phone in the same house, set a token first, then open the page with
it:

```bash
QUESTLESS_TOKEN=pick-something-long questless serve --host 0.0.0.0
# on the phone: http://<this computer's address>:8777/#token=pick-something-long
```

Use only letters, digits and hyphens in it. Other clients send it as `Authorization: Bearer pick-something-long`. The connection isn't encrypted,
so do this only on a network you trust.

## Share it as a web page

`questless web` turns the world and its game into a folder of plain files that plays on its own in
a browser, on a phone too. There is no server to run and nothing for players to install.

```bash
questless web                              # writes web/
python -m http.server --directory web      # try it at http://localhost:8000
```

Put the folder on any host for plain files. The page runs this same engine with
[Pyodide](https://pyodide.org), which is Python built for browsers, and answers the game's requests
to `/v1/` itself, so `game/` needs no changes. The same choices give exactly the same world as
`questless serve`.

- **The game must be JavaScript that calls `fetch("/v1/...")`**, as the starter does. For a game
  made in another engine, use the server.
- **The first visit downloads about 15 MB** and takes a few seconds or more. Players need a
  browser from 2024 or later (Safari 17.4, Chrome 119, Firefox 124).
- **Each player has their own world**, kept in their browser. If you change `world.toml` and build
  again, players start afresh. A newer Questless can do that too, when it no longer plays an old
  world the same way. Two tabs share one world, and the last to act wins.
- **Opening a long game takes a while**, because the page replays it from day 0. The starter's 60
  days take about a second, and several years can take a minute on a phone.
- **Files you delete from `game/` stay in `web/`.** Delete `web/` and build again to clear them.
- **Players can read the whole world**, its coming troubles included, and change it on their own
  device. Don't rely on it for prizes or rankings.
- **Python comes from the jsDelivr network.** To host it yourself, unpack the
  [`pyodide` npm package](https://www.npmjs.com/package/pyodide/v/314.0.8) into `web/pyodide/` and
  build with `--pyodide pyodide/`. It has its own
  licences: [MPL 2.0](https://github.com/pyodide/pyodide/blob/main/LICENSE) for Pyodide and the
  [PSF licence](https://docs.python.org/3/license.html) for Python.
- `--game folder` and `--out folder` say where the game is and where to write.
