# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- Players can sign what they do in worlds of several towns too, with one key for every town and for the road.
  `PlayerInRealm.sign_with` and `act_signed`, `travel` as a signed action, and `signing` in the `journey` of `GET /v1/realm`.
  Existing state hashes are unchanged. Guide: [docs/SHARED_WORLDS.md](docs/SHARED_WORLDS.md#8-signing-what-you-do).
- Linked worlds keep proof of each other's past. Each letter between two servers brings a seal of the sender's whole history,
  which stays in the receiver's. `questless ark check harbour.ark --witness valley.ark` says whether a copy is the
  history that Harbour told Valley of at the time. New event `link.retold`, `past` in `GET /v1/port`, `questless.ark.vouch` and
  `questless.promise.seals`. Existing state hashes are unchanged. Two linked servers both need this version, or their
  letters are refused. Guide: [docs/LINKED_WORLDS.md](docs/LINKED_WORLDS.md#they-keep-proof-of-each-others-past).
- Realms open fast too. `questless serve` keeps a copy of a realm beside its save, as it does for one world, and
  `Realm.save(path, quick=True)` and `Realm.load(path, quick=True)` do so in Python.
- `Realm.work_ahead()` gets towns of the wilds ready before somebody is near, and `questless serve` calls it, so setting
  off for a new place takes about one second in an old realm instead of four to six. Results are unchanged.
- Two servers can no longer run the same save and write over each other, and players are told when a server can't save:
  `saved` in `/v1/world`, and `"saved": false` in an action's answer.
- Players in a shared world can sign what they do (Ed25519, which browsers have). From then on nobody can act as them,
  not even whoever runs the world or a copy of it, and every replay checks the signatures again. New actions `sign_with` and
  `unlock`, events `player.signs` and `player.unlocked`, `{"signed": ...}` in `POST /v1/actions`, `Seat.act_signed` and the
  module `questless.signing`. Existing state hashes are unchanged. Guide:
  [docs/SHARED_WORLDS.md](docs/SHARED_WORLDS.md#8-signing-what-you-do).
- Players can make sure that a copy of their world is never only on its studio's computer. `fresh_copy_days` in a `[promise]` lets
  any player take one whenever none of them has a recent one, and `/v1/promise` shows who took one last.
  `questless ark keep` fetches a copy, checks it, and refuses one whose history isn't the one in the copy before it
  (also `questless ark check --since`). `ark check` lists other computers that a game's files name, and a world without a promise
  says so. Existing promises and state hashes are unchanged. Guide: [docs/OUTLIVING.md](docs/OUTLIVING.md).
- Towns that sleep. With `asleep` in a realm's `[quiet]` table, a town that nobody has been near for that many days stops,
  takes 60 to 100 KB and no time, and lives the days it missed when somebody comes back. `Realm.asleep` lists them.
  Existing state hashes are unchanged. Guide: [docs/REALMS.md](docs/REALMS.md#sleeping-towns).
  Seals now fit in realms with wilds after new towns are made.
- Realms of up to 100,000 towns. `[wilds]` in a realm file lays out towns and roads from the seed, and each town is only made
  when somebody first gets near, with the past it had on its own. `Realm.known()` gives the towns for a map,
  `Realm.unseen` how many nobody has been near, and `GET /v1/realm` has `unknown`. New realm: `open_country.toml`, with
  5,000 towns. Existing state hashes are unchanged. Guide: [docs/REALMS.md](docs/REALMS.md#the-wilds).
- Ports: two worlds that different people run can trade, and neither can break the other. A `[port]` table sets how much
  may cross, how far a price may be from normal before trade stops pushing it, and how far either side may be ahead. New
  actions `open_link`, `pause_link`, `resume_link`, `close_link`, `trust_link`, `settle_link` and `take_stock`, events `link.*`,
  `Simulation.port()` and the module `questless.link`. Existing state hashes are unchanged.
  Guide: [docs/LINKED_WORLDS.md](docs/LINKED_WORLDS.md).
- Two linked worlds can be on different computers. `questless serve` opens links (`POST /v1/links/<partner>`), keeps
  their keys beside the save in a file ending in `.links`, and carries signed letters to the partner's server
  (`POST /v1/letters`). Only one of the two has to be reachable. `GET /v1/port` shows the limits and how each link stands.
  New module `questless.post`. Guide: [docs/LINKED_WORLDS.md](docs/LINKED_WORLDS.md#on-two-computers).
- Truce jobs, for worlds with pirates that ask for them with `[quests.truce]`. When a crew has robbed the road every day
  for a week, a player can look for a toll that it and the owners can both live with. The truce holds while it is worth
  it to the crew, and the player is paid a share of what it saves. New action `propose_toll`, scenario
  `uneasy_truce.toml`. Existing state hashes are unchanged. Guide: [docs/QUESTS.md](docs/QUESTS.md#broker-a-truce).
- Investigations, for worlds that ask for them. With `[theft]`, people who go hungry may steal food at night. With
  `[quests.investigate]`, a guild whose members keep being robbed pays a player to find out who did it. They follow
  leads, each of which rules out suspects and takes a share off the pay, and then name somebody. New actions
  `look_into` and `accuse`, `Simulation.suspects()`, event `theft`, scenario `hungry_thieves.toml`. In a world with
  `[theft]`, what a person has and how hungry they are is no longer public. Existing state hashes are unchanged.
  Guide: [docs/QUESTS.md](docs/QUESTS.md#investigate-a-theft).
- Guard jobs, for worlds with pirates that ask for them with `[quests.guard]`. When a crew holds up goods on the
  road, the owners' guild or the town pays a player to lead armed hands and keep them safe. New action `guard`, new
  scenario `guarded_road.toml`. Existing state hashes are unchanged. Guide: [docs/QUESTS.md](docs/QUESTS.md).
- `questless serve` runs a realm of several towns, for one player or several. Every address answers for the town the
  player is in, `POST /v1/travel` takes them to another, and `GET /v1/realm` is the map. Under a promise, players
  download the whole realm from `/v1/ark`, write down seals, and their keys open their places in a copy. New
  `Realm.events()`, with the town of each event. Guide: [docs/GAME_API.md](docs/GAME_API.md#several-towns).
- Realms can outlive whoever runs them too. One `[promise]` in the realm file covers every town, `Realm.act()` checks
  in, announces an end or hands over, and `questless ark` keeps all the towns, and everyone on the road between them, in one
  file. `questless run our-realm.json` takes a saved realm on. New realm: `lasting_valleys.toml`.
- Worlds that can outlive whoever runs them. A `[promise]` in a world file says how much notice players get, who may
  take a copy and who may carry the world on. The end can't be announced with less notice, and
  when somebody takes over, the studio's power over events ends. No vote can change a promise.
- Arks: `questless ark make` puts a whole world in one file, with its history, its game and the engine it runs on, so
  it starts again with nothing but Python. `questless ark check`, `drill` and `open` prove it, practise it and carry
  it on, and players' keys still open their places. From a server: `GET /v1/ark` and `/v1/promise`. New
  events `world.closing`, `world.stays` and `world.handed_over`, new scenario `lasting_town.toml`, and
  `questless serve --save` runs a save that has no world file. Guide: [docs/OUTLIVING.md](docs/OUTLIVING.md).
- Quiet towns. With `[quiet]` in a realm file, towns that no player is near run by habit, which takes about a
  tenth of the time, and wake before a player arrives. No unit is gained or lost, and they still replay from their own
  log. Off unless a realm asks for it. New realm: `long_road.toml`. How close they stay to towns in full:
  [docs/REALMS.md](docs/REALMS.md).
- Several players in one realm: `[players]` in the realm file, `Realm.join("ada")`, and a seat in the town where they
  are. Starting coin is given once, and the limit on jobs counts all towns together. New realm:
  `shared_valleys.toml`.
- The player can travel between a realm's towns with coin and goods: `Realm.travel()`. `Realm.player()` says
  where they are and what they left elsewhere. New events `player.left` and `player.arrived`.
- Quests in a realm can name trouble in another town. `Realm.explain()` and `Realm.causes()` follow a shortage
  into the towns that used to send the goods, and name a road that closed. A realm file can extend another.
  New realm: `hard_winter.toml`.
- Realms: several towns that trade by road. A realm file lists towns, each any world file with changes, and
  the roads between them. On each road a trading house buys where a good is cheap and sells where it's dear,
  and towns can pool part of their taxes. `questless.Realm` in Python, and `questless run three_valleys`.
  New realms: `three_valleys.toml` and `two_stations.toml`. Guide and test results: [docs/REALMS.md](docs/REALMS.md).
  Worlds on their own keep their state hashes.
- Laws that say what they're for. A proposal to change a rule can carry an aim, such as at most 5% of people
  going hungry, and a number of days. It ends by itself, the world publishes the figures before and
  during, and `Simulation.law_effect()` replays the run without it to ask whether it was the law. A world can
  require this with `laws_end_within`. New event `law.ended`, new scenario `proving_town.toml`. Existing
  state hashes are unchanged.
- Several players in one world, from Python. A `[players]` table opens a world to a number of people,
  `Simulation.join("ada")` gives each a seat with their own coin, goods, jobs, post and private trades,
  and the action log says who did what. Joining never makes coin. The right to hold several jobs is
  earned, people who haven't had one lately go first, and players share one buying limit. New
  scenario: `shared_town.toml`. Design and test results: [docs/SHARED_WORLDS.md](docs/SHARED_WORLDS.md).
  Existing state hashes are unchanged.
- Players can give each other coin and goods where a world sets `[players] may_give`. They must
  still hold the coin they started with afterwards, so a second account's free coin can't be passed on. Everyone
  sees gifts.
- Old worlds open fast. `questless serve --save` keeps a copy of the world beside the save, ending in
  `.snapshot`, once it is 100 days old: a ten-year world opens in half a second instead of two minutes. In
  Python, `sim.save(path, quick=True)` and `Simulation.load(path, quick=True)`. `questless replay` and an
  ordinary `load` still replay from day 0, which proves that a save wasn't edited.
- `questless serve` no longer shows a save, or the files beside it, when it is kept in the game's folder.
- `questless serve --save` adds a line per change to a file beside the save, ending in `.running`, instead of
  writing everything again, so saving stays fast in a world with 100,000 actions. Stopping the server
  leaves one whole save. Older saves open as before. An older Questless doesn't read the
  second file, so stop the server before going back to one.
- `questless serve` for several players. The host's key runs the world and adds players, and each player's
  key only acts as them and never shows other people's coin or trades. `--when-ready` ends the day once
  everyone there is done. New addresses `/v1/players` and `/v1/ready`. Solo worlds answer as before.
- An institution that closes gives what's left of other people's gifts to the town, not its founder.
- Pirate crews. A new duty, `raids`, for any institution: a crew robs goods on their way to market,
  owners can pay to get them back, and the guards save more when they're fed and armed. Quests name
  raids as a cause. Players can join or found one only where the world's law sets `players_may_raid`.
  New scenario: `pirate_road.toml`.
- Votes on taxes and laws, where a world allows them. `[steering.vote.rules]` lists the rules players may
  change and how far, such as the tax on sales, the guards' wage or the highest loan fee. Four rights
  are protected from any vote unless the world's creator leaves them out. New action `propose_rule`,
  `Simulation.propose_rule()`, the event `rule.changed` and the scenario `voting_town.toml`. Existing
  state hashes are unchanged.
- Guilds players found. `found_guild` starts one with the player's own coin, `run_guild` changes its
  dues and what it offers, and `close_guild` ends it. People choose between guilds by who can help
  them and who charges less. Guide: [docs/GUILDS.md](docs/GUILDS.md).
- Newspapers. A new duty, `news`, for any institution: reporters check a rumour against what the town
  really made and sell what they found, and readers stop hoarding if there's no shortage. A player can
  be the editor. New scenario: `gazette_town.toml`.
- Insurers. A new duty, `cover`, for any institution: members pay a weekly premium and are paid when
  their work dries up. People weigh the premium against what they'd lose, and a disaster makes
  everyone claim at once. A player can work there and choose whom to cover. New scenario: `insured_town.toml`.
- Worlds say who steers them. A `[steering]` table opens the story desk to a studio, a campaign's game
  master with d20 checks, a vote of the players (simple, or a qualified majority of members and
  people), anyone in turn, chance, or a mixture. Each can have a first and last day, so a studio can
  hand its world over on a published date. New actions `propose` and `vote`, `Simulation.steering()`
  and `GET /v1/steering`. New scenarios: `campaign_town.toml`, `council_station.toml` and
  `wild_town.toml`. Guide: [docs/STEERING.md](docs/STEERING.md). Off unless used: existing scenarios
  and saves keep their state hashes.
- Jobs for players. `take_post` gives the player a seat as judge, lender or teacher,
  `Simulation.agenda()` lists what is waiting with the facts and the usual rule, and `decide` acts
  on it inside the charter. They're paid only for days when a decision
  was carried out. `post_record()`
  compares their decisions with a replay by the usual rule. On the dashboard and over HTTP
  (`/v1/agenda`), along with appeals (`/v1/appeals`). Existing state hashes are unchanged.
- Appeals. An institution in trouble asks for help before it fails, with re-measurable reasons. A
  player can `rescue` it, in full or in part, and is paid back with 20% on top if it recovers, or
  after its customers if it fails. A bank that asked for help stops lending until it's sound.
  `[chartering]` also limits court fees and how long any term in a charter may run.
  `Simulation.without_help()` replays the run without the player's coin. The dashboard shows
  appeals on the quest board and has an Institutions tab, and offers `bank_run` and
  `chartered_town`. State hashes change only in worlds with institutions.
- A way in for game makers. `questless new my-world` makes a folder with a world of your own (from
  the town or the space station) and a small browser game that runs on it. `questless serve` runs
  a world that any game can connect to over HTTP, with saves (`--save`) and days that can pass on
  their own (`--day-every`). It answers only this computer unless a token is set. Guide:
  [docs/GAME_API.md](docs/GAME_API.md). For one player, and not a production game server.
- `questless web`: a world and its game as a folder of plain files that plays in a browser, phones
  included, with no server and nothing to install. The page runs the same engine and gives exactly
  the same world. Guide: [docs/GAME_API.md](docs/GAME_API.md#share-it-as-a-web-page).
- `Simulation.events()`: what happened in a world as a numbered list, in a documented format
  (`questless-events/1`). It only reads the world, so state hashes and saves are unchanged.
- Built-in worlds by name, such as `questless run iron_shortage`, in the CLI and in
  `Simulation.from_scenario()`. The package now includes the scenarios and the dashboard, so an
  installed copy works without the repository. The build backend is now hatchling.
- A shock's `factor` can be at most 1,000,000. Far larger ones stopped a world for good. A save that
  used one no longer loads.
- Worlds and pieces anyone can add with one file (`community/`). `[scenario] uses` builds a world
  from other people's institutions and crises, `rename` fits a piece to another setting, and a
  piece can't alter what the world already has. `[credit]` names a file's author, and
  `Simulation.credits()` and `questless credits` list everyone a world is built from. Credits are
  kept in saves and don't change state hashes.
- `questless check` runs a world or a piece on several seeds and says in plain words whether it
  holds up. Every file in `community/` is tested without its author writing a test.
- Five examples: *The Last Wells* (a settlement after the collapse), a credit union, a trade
  school, raiders and a failing seam.
- `USED_BY.md`, with a credit line and a badge.
- The story desk, first version (W17 in [docs/WORLDS.md](docs/WORLDS.md)). A `[story]` table gives a
  world a published budget and a list of pressures, such as a hard winter. A storyteller starts
  them with the `press` action, or with a plan file (`questless run --story`), and gives a reason.
  A pressure is an ordinary shock, so it only changes how much gets made or moved. Quests name it in their
  evidence with a new kind, `pressure`. `Simulation.story_effect()` replays the run without the
  story. In a world with a story desk the `shock` action is refused. New scenarios:
  `storytellers_town.toml` and `storytellers_station.toml`. Guide:
  [docs/STORY_DESK.md](docs/STORY_DESK.md). Off unless used: existing
  scenarios keep their state hashes.
- Tales: `questless run --tales` and `Simulation.tales()` list a run's ten most dramatic true
  stories, ranked by the days people had a quest open for them and told from the quests' own records.
  Works in every world. Guide: [docs/STORY_DESK.md](docs/STORY_DESK.md#finding-the-true-stories).
- Rumours: a new shock effect, `hoarding`, makes people try to keep up to ten times their usual stock of one
  good. A storyteller can spread one from the story desk, a world file can schedule one, and a game can start one with
  `shock(..., good=...)`. Quests name it in their evidence beside a new kind, `stocking_up`, and
  show a failed harvest only if there was one. Two new stories: `loose_talk.toml` and
  `false_alarm.toml`. A rumour from the desk lasts at most 20 days. `story_desk()` also gives each pressure's `most_points`. Existing scenarios keep their
  state hashes. Guide: [docs/STORY_DESK.md](docs/STORY_DESK.md#spread-a-rumour).
- The institution kit, first version (W1 in [docs/WORLDS.md](docs/WORLDS.md)). `[institutions]` in
  a scenario builds banks, courts, universities or mixtures from one charter format: staff,
  duties (`deposits`, `loans`, `hearings`, `courses`) and a required rule for who is paid if it
  fails. Institutions that miss what they owe for `grace_days` in a row fail, and
  `Simulation.why_failed()` gives reasons that re-verify against their books. Players can `found`,
  `support` and `close` them, and `[chartering]` holds the world's limits. New scenarios:
  `chartered_town.toml` and `bank_run.toml`. Guide: [docs/INSTITUTIONS.md](docs/INSTITUTIONS.md).
  Off unless used: existing scenarios keep their state hashes.
- Two vision pages, with nothing in them built in the engine. `docs/WORLDS.md` covers worlds that
  outlive their studio, what people could do and learn, and 28 new ideas.
  `docs/LINKED_WORLDS.md` designs controlled trade and travel between separately owned worlds.
  `experiments/linked_worlds.py` tries the trade rule on two unmodified worlds: over 5 seeds, a
  lying partner got the 200 food set aside for it and no more, and both worlds conserved
  everything and replayed alone. Honest shipments didn't reduce hunger, and moved the food price by
  up to 53% on one day, so the design needs a price brake before any real trade.
- Tested causes (`questless.attribution`, `Simulation.tested_causes()`, `questless run --causes`
  and a button in the dashboard). For every shock that had started by a quest's day, cited or
  not, the run is replayed without it to see whether anyone still posts a quest for the same good
  within 14 days. Each replay is repeated with three 0.1% nudges, and a verdict (needed, needed
  together, not needed) is given only when all agree. Over 10 seeds not used to design it, a
  placebo shock next to a real one was never called needed (0 of 2,536), and the real shocks were
  for 85-89% of quests, or 46% in the drought. Replays run past today with only the shocks that
  had started, so live quests get a verdict and a shock that hasn't started is never named or
  felt. With several shocks running, the quest counts can depend on when the others will end. Recorded
  chains, state hashes, saves and `but_for()` are unchanged. Design reviewed by a Claude Opus
  subagent, which found that the first version blamed harmless shocks.
- Job switching (`[mobility]`, off by default). An NPC in a farming, mining or smithing job that
  has produced nothing for 20 days moves to the trade whose members actually earn the most
  (median realised income over 30 days, scaled to its skill), if that beats its own by 1.5
  times and 5 coin a day. At most one move a day, a 60-day cooldown, and nobody moves while on
  a live contract. A move keeps coin, goods and traits, brings site stock home, and changes
  guild; the new guild buys any loan from the old one. Professions are hashed only while it's
  on. `TickStats.moves` records each move. Policy files: `job_switching.toml` and
  `job_switching_and_loans.toml` (`mobility.` is now a rule a policy may change). Over 10
  seeds × 1,500 days, switching moves the stranded smiths of D3 into farming (about 4 moves a
  run): hunger falls from 3.7 to 0.1 NPCs, and with loans as well tools stay within 40% of
  base on 10 of 10 seeds and the coin Gini falls from 0.50 to 0.22. It doesn't fix D1, and it
  can't be combined with land claims yet. Design reviewed by a Claude Fable 5.2 subagent.
- Worlds defined in data. A scenario now declares its own goods, professions, sites and recipes;
  they used to be fixed in code. New keys: `role` on a profession (`hauler` moves goods to market,
  `guard` is paid by the town), `needs.staple` (the good everyone uses daily) and `[labels]` (what
  quest text calls the town, its guards and its roads). Two sci-fi scenarios show it:
  `station.toml`, where the staple is oxygen crafted from ice, and `reactor_failure.toml`. Guide:
  [docs/MAKE_A_WORLD.md](docs/MAKE_A_WORLD.md). Existing scenarios, state hashes, quest text and saves from
  v0.2.0 on are unchanged. In Python, `Asset`, `Profession` and `Site` are now interned strings
  rather than enums, so they can't be iterated and have no `.value`: use `world.goods`,
  `config.professions`, `config.sites` and `str(x)`.
- A shock at a site where goods are crafted is now cited as a cause. Only gathering sites were
  traced, which no shipped scenario could reach.

### Fixed
- A review of everything merged since 0.3.0 found these:
  - A player could found a pirate crew whose wage nobody can pay, and close it after its first raid to keep the loot
    (about 50 coin a day in `pirate_road`), or take a seat in their own crew for the same. A founder now gets back at
    most what they put in: no wage for that seat, and what nobody was paid to share goes to the town.
  - `questless serve` showed, and `questless ark` packed, another world's save and key file if they lay in the game's
    folder. Saves and keys are now recognised by what is in them, whatever they are called.
  - A shock lasting a number of days with thousands of digits stopped a world from ever being saved and stopped the
    server's clock. A shock now lasts at most 1,000,000,000,000 days, and quantities have a limit too.
  - `run_guild` never worked over HTTP.
  - A realm's town fell quiet while an institution a player founded was open there, so its savers and debts stood still.
  - A guard job could blame hungry or unarmed guards, and whatever disarmed them, in a world with `watch = 0`, where
    guards never stop raiders.
  - A malformed address was answered with 500, and a request cut off half-way could still be acted on.
  - `run --save` onto a folder and `export --out` onto a file ended in a traceback. `run` now says so before it runs.
  - A save in which one of these happened may not replay, because the world would now go differently.
- A road shock that held nothing up is no longer cited as a cause. A road at 80-95% capacity
  still moved the whole backlog, yet contracts for ore or food shortages blamed it: with a 95%
  road beside a mine collapse or a drought, all 63 such citations over 4 seeds failed
  `but_for`. A road shock now counts only if goods were left waiting on at least one of its
  days. Site shocks that barely matter (a mine at 99% alongside a real collapse) are still
  cited; see `but_for` for whether a shock was necessary.
- Two identical shocks on the same day (the dashboard's Shock button pressed twice) are both
  cited. Only the first was.
- The dashboard's event log listed scenario shocks, with their end date, before they happened.
  It now shows what `Simulation.shocks()` has announced.
- Crashes: guild loans with a thrift trait of 1.0 (division by zero); a transport job for a guild
  with no coin when haulage is free (now counted as "unfunded"); a player shock with no name,
  which failed days later when a contract cited it. A shock with a missing name or a factor that isn't a number is now an
  `ActionError`.
- `questless run`, `replay` and `repro` print one line and exit 2 for a missing or invalid file.
  `repro` used to exit 1, its code for "reproduced". `run`, `export` and `diff` reject negative
  days and empty seed lists instead of reporting success on no data.
- A run with a negative seed saved a file that couldn't be loaded.
- `docs/VALIDATION.md` D3: the "off" row said 2 of 10 seeds stay near base; measured the same
  way as the other rows it's 4 of 10 in the second year and 3 of 10 late.

## [0.3.0] - 2026-11-27

### Changed
- Shock aftermath is attributed. The causal walk dropped a shock 7 days after it ended, and
  60 days after it started it also lost the pre-shock baseline, so the long poverty trap after
  the mine disaster (broke miners can't buy tools, so ore stays low) produced quests that cited
  no root cause. A severe site shock (factor below the 0.85 drop threshold) is now still cited
  while its site's 7-day output has not been back to 85% of its pre-shock normal on any day
  since it ended, through a new measured `shock_aftermath` step ("has not recovered: at best
  X/day since the shock ended"; new metric `produced_peak`). Over 3 seeds × 120 days, Mine
  Disaster contracts citing no shock fall from 177 of 330 to 1, and Iron Shortage from 70 of
  145 to 23. Drought is unchanged, because farm output recovers; its later contracts are about
  ore. Checks: mild shocks (factor 0.86-0.95) are never blamed (placebo, 0 items); every
  contract still rebuilds from a replay; and of the aftermath-cited contracts with a conclusive
  but-for verdict, 115 of 122 pass (the rest are needs the baseline posts anyway). The economy
  and state hashes are unchanged, since provenance isn't part of the hashed state. Design
  suggested by a Claude Fable 5.2 subagent.

### Added
- Strict provenance checks (`questless.audit`). `audit(world)` replays the run from the scenario
  and action log and compares every contract with the one the replay posts: its terms, every
  step of its evidence chain, and the state hash taken when it was posted. An invented root
  cause, an edited decision record (`need_persisted`, `funding_decision`) or changed contract
  terms are now caught; re-measuring numbers alone missed them. A world changed outside the
  action log raises `NotReplayable` rather than reporting forged contracts.
  `Simulation.verify()` now runs both checks, sharing one replay per world state (about 0.15 s
  for a 70-day run, then microseconds per contract), and `Simulation.audit()` checks every
  contract at once. The dashboard's "Verified" line says what was checked.
- But-for checks (`questless.audit.but_for`, `but_for_all`, `Simulation.but_for`). For each shock
  a contract cites, the run is replayed without it to see whether the need was met anyway: a
  contract for the same good serving any of the same NPCs (so guild pools count), posted within
  7 days or still live. A contract citing several shocks also gets a joint test with all of them
  removed, which separates "neither was necessary alone" from "they caused it together". Player
  actions follow their contract by need and posting day, because ids shift once a shock is
  gone. A verdict is marked inconclusive when the run ends before the window does, or when any
  player action had to be dropped or was refused: a player reacts to the world, so a fixed
  action log can't say what they'd have done without the shock. Over 4 shock scenarios × 5
  seeds × 120 days with no player, all 486 contracts that cite a shock pass, conclusively. That
  is weaker evidence than it sounds, because the shipped baseline posts almost nothing on its
  own; the overdetermined two-shock test is the one that shows the check can fail.
- Type checking: `mypy` runs in CI on every Python version (settings in `pyproject.toml`). It
  found 17 issues, all fixed. Most were unguarded `None` cases that can't happen today: a
  closed contract's `closed_tick`, a guild contract's `guild_id`, a day's contract report, a
  missing evidence baseline. One was a real slip: the report read a guild's treasury with the
  string `"coin"` instead of `Asset.COIN`, which only worked because `Asset` is a `StrEnum`.
- Guild working-capital loans (off by default): `loan_limit` and `loan_repay_share` in a guild's
  policy. A member who can't afford a replacement for broken equipment, or a smith who can't
  afford ore, borrows enough to bid after its food reserve and repays half of each day's gain
  before dues, up to the limit and never below half the guild's reserve. Debt is kept in
  `NPC.carry["guild_loan"]`; `GuildReport` gains `loans` and `repaid`. With
  `experiments/stress/policies/guild_loans.toml`, D3 goes away: tools stay within 40% of base
  on 10 of 10 seeds through day 1,500 (2 of 10 without), ore rises from 13.4 to 16.6 a day, and
  the coin Gini falls from 0.50 to 0.27. It doesn't fix D1, so it isn't the default yet; see
  `docs/VALIDATION.md` D3. Design reviewed by a Claude Fable 5.2 subagent.
- `docs/VALIDATION.md` D3: with no shock at all, 8 of 10 baseline seeds lock into a state with
  tools at 32 to 55 (base 24), less ore, permanent hunger and a coin Gini near 0.6. Smiths go
  broke, can never afford inputs again, and the survivors' capacity sets the price. Diagnosed
  with a Claude Fable 5.2 subagent and tracked by a strict `xfail`
  (`test_divergence_d3_the_baseline_stays_near_its_base_prices_for_two_years`).

## [0.2.0] - 2026-11-27

### Added
- `sell`: the player can sell goods they hold to NPCs who would buy them in the market, at
  today's price, paying the market tax. Also `Simulation.sell()`.
- `[needs] unsold_jitter_days` (default 0, off): spreads each NPC's `max_unsold_days` by up to
  that many days either way, fixed per NPC and seed, so producers don't all pause on the same
  day. Over a year of the baseline (5 seeds), a spread of 2 takes the days on which every miner
  paused at once from about 2 to 0.
- Golden state hashes: each shipped scenario must reach a pinned state after 60 days
  (`tests/test_golden_hashes.py`), so accidental behaviour changes fail even across Python
  versions.
- Strict `xfail` tests for provenance forgeries `verify()` doesn't catch yet: an invented root
  cause and edited decision records.
- A `slow` test marker (`uv run pytest -m "not slow"`), Python 3.13 in CI and the classifiers, a
  CI job that installs the `demo` extra so the dashboard tests run, `py.typed` and
  `[project.urls]`.
- Roadmap and build guide: six new v0.4 milestones, open for contributors. Spoilage and
  storage (M61), know-how that rusts and is taught (M62), players hiring NPCs (M63), tool rental
  (M64), scrap and recycling (M65), and market fair days (M66).
- Roadmap and build guide: three new v0.5 milestones (voice check-ins and real breaks, M69; the
  weekly newspaper, M70; accessibility and one-switch play, M71) and a new v0.6 scope, a world
  connected to the real one: real weather (M67), clean-energy simulation (M68), cross-game
  federation (M72) and science from play (M73).
- Roadmap and build guide: offline basics (M75, v0.5), a tabletop AR map (M76) and worlds that
  never die (M77, both v0.6).
- Roadmap and build guide: guilds on prescription (M79, v0.5), idle devices doing science on
  clean power (M78) and a policy lab for real towns (M80, both v0.6).
- Roadmap, build guide and research evidence: career tasters (M81, v0.5), built on the evidence
  that career games work when play is followed by reflection, conversation and real encounters.
- Roadmap, build guide and research evidence: co-operatives against companies (M82, v0.4). Worker
  co-ops vote on pay cuts, reserve draws or layoffs, so the research pattern (co-ops cut pay,
  companies cut jobs) has to emerge rather than being coded in.
- Land and mine claims (M60), off by default: `[claims] enabled = true` gives every gatherer the
  claim they work. A tenant pays the owner `rent_share` of the day's output value. An owner short
  of coin sells a claim to the richest NPC and rents it back. `TickStats` gains `claims` (rent,
  sales, the top decile's share of claims) and `wealth_gini` (coin plus claims at their price),
  and the export adds per-NPC `claims_owned`, `claim_value`, `rent_paid` and `rent_received`.
  Over a year on the baseline (20 seeds), trading claims raises the wealth Gini by
  0.063 ± 0.016 against claims that never trade, and makes wealth ranks stickier (day 30 against
  day 364: 0.56 against 0.46). Policy overlays may switch claims on
  (`experiments/stress/policies/claims.toml`).
- `docs/VALIDATION.md`: stylized facts from the literature, each checked on 5 seeds by
  `tests/test_stylized_facts.py`. Supply shocks raise prices, food prices recover after a
  drought, shortages cause hunger, and wealth ranks persist without being fixed. Two known
  divergences are tracked as strict `xfail`s or bounds: iron ore prices don't recover after the
  mine disaster (D1), and baseline coin reaches real-world concentration over a year without
  any capital to earn on (D2): right level, wrong cause.
- Research export, part 2: `--player local|importer` puts a scripted player in every run, so
  quests get delivered, and adds `player_days.csv` plus `player` and `player_profit` in
  `runs.csv`. `--transactions` writes every ledger entry to `transactions.csv` (about 600 rows a
  day). `ScriptedPlayer` moved from `experiments/shock_vs_baseline.py` to `questless.bots`. With a
  local player in every run of Iron Shortage (20 seeds), the top-decile levy no longer lowers the
  final Gini (−0.005 ± 0.019) and hunger rises by 11.7 ± 5.1 NPC-days, so a policy's effect
  depends on whether players are there.
- Percentile levy brackets: a `[[town.levy_brackets]]` entry can give `percentile = 0.9` instead
  of a fixed `threshold`, and each day's threshold becomes the NPC wallet at that rank. The fixed
  brackets in `progressive_levy.toml` (500 and 2,000 coin) only touched 0.8% of NPC-days on Iron
  Shortage; the new `levy_top_decile.toml` (6% above the 90th percentile, 10% above the 99th)
  lowers the final coin Gini by 0.029 ± 0.012 over 20 seeds, against 0.005 ± 0.002. Each day's
  resolved thresholds are in `TickStats.levy_thresholds` and the export's `daily.csv`.
- Research export: `questless export <scenario> [--policy <toml>]... --seeds 20 --out data/` runs
  the scenario and each policy arm on the same seeds and writes `daily.csv`, `npc_days.csv` (one
  row per NPC per day), `events.csv` (shocks and changed rules), `runs.csv` (with state hashes to
  rerun against) and a generated `codebook.md`. `experiments/analyse_export.py` is a worked
  example: on Iron Shortage over 20 seeds, the progressive levy lowers the final coin Gini by
  0.005 ± 0.002, and wealth ranks on day 30 and day 119 correlate at 0.36. The policy-overlay
  loader moved from `experiments/stress/policy.py` to `questless.policy` so the CLI can use it.
- Coin concentration (M58.1): each day records the Gini of NPC coin and the share held by the
  richest 10%, as `coin_gini` and `coin_top10_share` in `timeseries()`. On the baseline the Gini
  drifts from 0.23 to 0.18 over the first month. Guild, town and player accounts are left out.
- Exploit evidence (M52.4): for every exploit the hunt flags, `hunt.py` saves a replay to
  `experiments/results/exploits/` and lists the coin flows behind the gain, by who paid and who
  was paid. The hoarder on Iron Shortage (seed 9) took 1,261 coin from the blacksmiths' guild and
  individual smiths and spent 590 on miners and caravans.
- Planted-exploit test (M52.5) and a fourth attacker, the prober, which accepts every contract and
  tries to deliver it before sourcing anything. With a #43-style hole planted (a procurement
  contract that pays when nothing is delivered), the hunt flags the prober on every seed; on the
  shipped scenarios it finds nothing.
- Policy stress tests (M52.1, M52.3): a policy is a TOML file that `extends` a scenario and may
  change only its rules (town, contracts, legitimacy, transport fee, import markup, guild dues and
  policy); `policy.diff` lists what changed. `experiments/stress/hunt.py --policy <file>` plays
  every attacker and honest player before and after the policy on the same seeds and flags any
  attacker that wins on most seeds only after it. Example: a progressive levy on Iron Shortage
  opens no new exploit.
- Exploit hunters (M52.0): `experiments/stress/hunt.py` runs three scripted attackers (claim and
  wait, buy before a scheduled shock, accept and abandon) against two honest players on the four
  shock scenarios, 10 seeds each, and reports gain per day and the hunger each one adds. No
  large exploit: hoarding iron before Iron Shortage wins narrowly on 6/10 seeds and adds hunger;
  the others don't beat honest play. Results in `experiments/results/exploit_hunt.md`.
- Economy checks on every pull request (M23): `questless diff --base <ref>` runs every scenario
  on 10 seeds on the base commit (in a temporary git worktree, with its own engine) and on your
  working tree, then writes `economy-diff.md` and `.json`. Significant changes are listed in plain
  words; the check fails on broken invariants, on state-hash changes nothing explains, or on
  limits in `.questless/ci.toml`. The Economy workflows post the result as one comment per pull
  request, using the two-workflow pattern so fork code never gets a write token.
- Bug reports that replay themselves (M28.1, M28.2): `Simulation.bug_report(note, observation)`
  bundles the save with a checkable observation (metric, day, operator, value), and
  `questless repro bug.json` replays it and says **reproduced**, **not reproduced** or **replay
  mismatch** (exit 1, 0 and 2, ready for `git bisect run`).
- Scenario `legitimacy_spiral.toml` (M48.5): a town that starts with 300 coin and legitimacy on
  stays trapped, with legitimacy near 0.45, levy evasion and unpaid wages, on 10 of 10 seeds. The
  normally funded baseline with legitimacy on stays near 0.96 for a year with no unpaid days.
- Legitimacy and levy evasion (M48.1, M48.2), off by default. With `[legitimacy] enabled = true`
  the town's authority falls fast when guard wages go unpaid or NPCs go hungry and recovers slowly;
  while it is low, NPCs evade the upkeep levy and keep the coin, so nothing is created or
  destroyed. Recorded as `TickStats.legitimacy` and `TickStats.levy_evaded`.
- Economy diff core (M23.1, M23.2, M23.4): `questless.diff` measures a run (price index and
  shortage days per good, hungry NPC-days, recovery days, contracts posted and delivered, coin by
  sector, invariant failures), runs a scenario × seed grid in one or several processes with
  identical results, and compares two grids paired by seed, flagging only changes beyond
  seed-to-seed noise and at least 3%.
- Civilization DNA groundwork (M54.1): `questless.founding.mutate(cfg, rng)` returns a colony's
  config, nudging only the knobs listed in an optional `[founding.bounds]` table within their
  ranges, and `mutations(parent, child)` lists what changed. Only institutional knobs may be
  listed (levy, wages, market tax, guild dues and relief); the strict loader checks the result.
- Experiment: `experiments/late_joiners.py` runs the scripted player joining a fresh world and a
  world that has run 1,000 days, with the shock moved to the same point in the player's time, and
  compares them at equal days played (M58.2). First results: the old world doesn't treat a
  newcomer worse (first contract 2-4 days sooner, similar or higher profit with a wider spread).
- Progressive upkeep levy: optional `[[town.levy_brackets]]` (threshold, rate) above the flat
  `upkeep_rate`, each bracket taxing only the coin that falls in it (M58.3). Without brackets the
  levy and every state hash are unchanged.
- `causes.graph(world, contract)` and `Simulation.graph(contract_id)` export a quest's causal chain
  as JSON: evidence as nodes (with their sentence and measure keys) and cause-to-effect edges
  (M55.0). Ready for the map (M15) and the wiki (M25).
- CONTRIBUTING: "Giving everyone a turn". One claimed issue and one open pull request per
  person at a time, `good first issue` tasks kept for first-time contributors, and every bug fix
  needs a test shown to fail without the fix. The pull request template asks for both.
- Dashboard: a "Show as % of normal" toggle on the Economy tab plots prices and production
  relative to each good's average over days 10-14, with a dotted 100% line (M14.1, #15).
- Metrics: `price_index`, `produced_index`, `unfilled_pct` and per-guild `escrowed` series.
- Quests open with a one-sentence summary read off the evidence chain: root cause, key effect and
  who pays for what (M16.1). It only repeats numbers the chain recorded. `Simulation.summarise()`.
- Quest cards show an estimated profit: the reward minus the cheaper of buying the missing units
  at market or a caravan that arrives in time (M16.2). `Simulation.quote()` and the pure
  `quote_buy`, `quote_caravan` and `quote_contract` helpers expose the same numbers.
- Provenance: `series(world, key, start, end)` re-measures an evidence key day by day, and
  `Simulation.evidence_series(contract_id, step)` returns it for one chain step, so evidence charts
  show exactly the numbers `verify()` checks (M15.1).
- Dashboard: each measured fact in a quest's "Why?" chain is clickable. Picking one highlights it
  and charts it day by day from `evidence_series`, with its normal and threshold lines and the
  recorded value marked (M15.2).
- Run report: `questless.report` builds a summary of a run (production, hunger, live contracts,
  guild treasuries) and renders it as Markdown or a standalone offline HTML page with SVG
  sparklines (#29, thanks @RajGahoi).
- Dashboard: a grey warm-up band covers days 0-9, and shocks are drawn as neutral hatched bands
  labelled above the plot (M14.3, #26, thanks @RajGahoi).
- Roadmap and build guide: ten milestones from the #53 idea bank, with tasks, tests and
  pitfalls. v0.3 gains legitimacy and levy evasion (M48), beliefs and rumours (M49), policy stress
  tests (M52), unpaid guards turning bandit (M56) and amnesty and debt jubilee (M57); v0.4 the
  invisible border (M53), civilization DNA (M54) and infrastructure dependency maps (M55); v0.5
  told history versus the log (M50) and records that decay (M51).
- Research evidence for roadmap milestones (docs/RESEARCH.md), starting with M58, fairness for
  late joiners: findings by lever from 34 peer-reviewed papers, with APA references and DOIs.
- Research evidence for the proposed respectful-play milestone: what harms players (pressure to
  play, not hours played) and which levers help, from 27 peer-reviewed papers.
- Roadmap and build guide: M59, respectful play, in v0.3. Schedule bots (a grinder, a parent, a
  shift worker, a weekend player and a returner) and an economy check that fails when a change
  makes being away costlier or rewards streaks, appointments or short windows.

### Changed
- `World.npcs_in_order()` sorts once instead of on every call, and the contract board no longer
  rebuilds the live list for each candidate. No change to results: every scenario reaches the
  same state hash as before.
- GitHub Actions are pinned to commit SHAs (Dependabot keeps them current).
- README: the test count, run time and milestone count were out of date, and the provenance
  guarantee now says what `verify()` does and doesn't check.
- `docs/VALIDATION.md` D1 diagnosed: iron ore doesn't recover after the mine disaster because
  miners and smiths go broke during the shock, not because ore stays plentiful. On seeds 2-4 the
  market freezes: miners hold 80 unsold ore, smiths with about 4 coin each can't buy the 2 ore a
  96-coin tool needs, and the ore price slides to its floor. The trap is kept as designed; a
  scripted player doesn't escape it either (1 of 5 seeds), which a new strict `xfail` records
  until relief and loan quests (M17) land.
- Dashboard: unmet demand is plotted as a share of demand from buyers who could pay (0-100%), so
  low-volume goods are as visible as food (M14.4, #14).
- Dashboard: guilds have their own colour set, and the treasury chart starts at zero (M14.5,
  #25, thanks @RajGahoi).
- Dashboard: the brand, day and time controls share one compact sticky header, and the intro
  text moved into the "How it works" tab (M14.6, #27, thanks @RajGahoi).
- Quest board: contract types use plain words ("Guild order", "Town order", "Transport job"), and
  pooled needs say which guild or town order covers them (M16.3, #22, thanks @RajGahoi).

### Fixed
- Two shocks at the same site at once: each provenance line now reports its own factor (0.5 and
  0.2) instead of their product (0.10 on both lines). A new `shock_factor` metric lets `verify()`
  re-measure it.
- Outside traders skip a good they can't afford and keep buying cheaper goods after it, instead
  of stopping at the first one (`market._export`).
- Research export: `npc_days.csv` counted the coin and goods of NPCs who work at the market
  (smiths) twice, because their work site is their own account. Wealth mobility on Iron Shortage
  is 0.36, not the 0.63 first reported.
- A player can no longer corner a good ahead of a shock (#93). The exploit hunt found that buying
  iron ore before the scheduled Iron Shortage out-earned honest play on most seeds and left smiths
  hungry. `Simulation.config` no longer shows the shock schedule; `Simulation.shocks()` lists
  shocks once they start, without saying how long they last. Hiding dates alone made it worse
  (buying on the announcement won on 12/20 seeds), so a player may now also buy at most
  `player.max_buy_share` (25% in the baseline) of a good's sellable stock each day. The hoarder
  now beats honest play on 3/20 seeds in Iron Shortage and none elsewhere.
- Pools no longer block members they give nothing to (M13.8, #46). A partly funded guild or town
  pool listed every short member, even those it gave 0 units, and suppressed their own contracts
  until it closed; so did members who ran short after the pool was posted. Pools now list only
  members who get units, and only those members count as covered. Over a 120-day run, needs
  suppressed as "covered by pool" fall from 1,204 to 208 in Mine Disaster and 315 to 109 in Iron
  Shortage. A guild may now fund its pool and a left-out member's own contract at the same time.
- The town no longer runs dry in long runs (M13.12, #72). Guard wages were 10-12 coin a day more
  than the levy and market tax brought in, so on seed 3 the treasury hit 0 by day 632 and guards
  went unpaid on 341 of 2,000 days. The baseline now has a reserve target: while the town holds
  less than `town.reserve_days` (10) days of wages, every levy rate rises by `town.reserve_rate`
  (2%) until it recovers. On seeds 1-5 over 2,000 days the town stays above 1,790 coin after day
  365 and no guard goes unpaid, with legitimacy on or off; so does Mine Disaster moved to day
  1,015. `reserve_days = 0` turns it off; `legitimacy_spiral.toml` does, to keep showing the trap.
- Saves of worlds whose guilds have no `max_treasury` load again; the absent ceiling was written
  as `None`, which the loader rejected.
- Guild treasuries no longer hoard the town's coin in long runs. A guild's coin above its new
  `policy.max_treasury` (3,000 in the baseline) pays the daily upkeep levy to the town, reported
  as `GuildReport.upkeep`. Over 2,000 days on seeds 42 and 7, unpaid guard days fall from 899 and
  1,211 to 0, and no guild holds more than 19% of all coin. Runs of 365 days are unchanged
  (M13.10, #48).
- Causal chains cite only shocks that cut output and overlap the shortage (allowing 7 days for
  stocks to run down), most recent first. A ×3 boom or a collapse that ended weeks earlier is no
  longer blamed for a later shortage, and quest summaries name the right event (M13.9, #47).
- Scenario files that set a number to `nan`, `inf` or `-inf` now fail to load with a clear
  "must be a finite number" error, instead of crashing partway through a run (#10, thanks
  @Electlive2).
- Player shocks with a `nan`, `inf` or `-inf` factor are rejected with a clear error before
  anything is scheduled, leaving the world unchanged (M13.2, #21, thanks @RajGahoi).
- Guild treasury reports are taken after the day's contract escrow, so the dashboard's treasury
  card and chart agree (M13.3, #13).
- `Simulation.step()` raises `ValueError` for a negative number of days instead of doing nothing,
  and unknown contract, NPC and guild ids raise `UnknownIdError` (a `KeyError`) with a plain
  message such as "unknown contract 'C-9999'" (M13.4, #24, thanks @ZeeEmn).
- Quest summaries name the good each quoted number belongs to, preferring the contract's own good,
  so an iron-ore contract no longer quotes the tools figures (M13.6, #50, thanks @Golden007-prog).
- When the town can't afford every guard's wage, the guards it pays rotate from day to day instead
  of the same ones always going unpaid (#52, thanks @jay23606).
- Transport contracts pay only for the units actually hauled; the unhauled share of the reward
  goes back to the funder, reputation scales the same way, and a contract with nothing left to
  haul can't be delivered. Quest cards estimate the reward from what is still there (M13.5, #43,
  #57, thanks @RajGahoi).
- A guild pool contract leaves out members who already have their own live contract for the same
  good, so no one is funded twice; the board check now fails if anyone is (M13.7, #45, #59,
  thanks @RajGahoi).

## [0.1.0] - 2026-10-21

First public prototype.

### Added
- **Engine** (stdlib only):
  - a 100-NPC settlement with farmers, miners, blacksmiths, merchants and guards;
  - one ledger with per-tick conservation checks;
  - a market with stock-and-flow pricing and an effort supply curve;
  - aggregate transport;
  - guild dues and working-capital relief;
  - a town levy and wages;
  - time-bounded shocks.
- **Contract engine:**
  - scarcity tracking, kept separate from poverty;
  - procurement, guild supply, town supply and transport contracts;
  - escrowed (and partial) funding, deduplication, cooldowns, caps, feasibility checks and a
    minimum reward;
  - expiry and withdrawal, plus outcome measurement after delivery.
- **Provenance:** a causal walk to root causes, evidence that `verify()` can re-measure, and
  quest lineage.
- **Player:** accept, buy, caravan, deliver, abandon and shock, all logged.
- **Saving:** save files that replay exactly, verified by a state hash.
- **Interfaces:** the `questless.Simulation` API and a CLI (`run`, `replay`, `demo`).
- **Scenarios:** baseline, iron shortage, mine disaster, drought, bandits (TOML with `extends`).
- **Dashboard:** Streamlit and Plotly (`demo` extra).
- **Experiments:** calibration report and a shock-vs-baseline experiment (`experiments` extra),
  with results in `docs/RESULTS.md`.
- **Tests:** 153 tests, including a chaos player, cross-process determinism, counterfactuals
  and multi-seed scenario checks.
- **Docs:** architecture, simulation spec, demo guide, plan and evaluation.

### Added (project docs and tooling)
- Public roadmap from v0.2 to v0.5 (docs/ROADMAP.md) and a build guide that splits every milestone
  into issue-sized tasks (docs/BUILD_GUIDE.md).
- Design documents: megaserver blueprint, crypto and blockchain assessment, privacy and identity,
  real-world skills, and the v0.1 stress-test review.
- Contributor guide, security policy, code of conduct, pull request and issue templates, and a
  security CI workflow (bandit, pip-audit, gitleaks) with Dependabot.

### Security
- Upgraded Pillow (a dependency of the dashboard and chart extras) from 12.3.0 to 13.0.0 to fix
  known vulnerabilities.
