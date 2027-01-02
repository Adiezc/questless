# Bigger worlds: what people could do in them

Status: vision draft, 2026-12-29. Part of the [blueprint](BLUEPRINT.md). How worlds connect is in
[LINKED_WORLDS.md](LINKED_WORLDS.md).

EVE Online and World of Warcraft showed that millions of people will treat a shared world as a
real place. The next worlds can go further. People could found a bank, argue a case, chart a
trade route, discover how the world's physics works, defend a city's records from forgers, or
write its history. They would learn how those things work because the world needs them done.

**The aim is an open rulebook for whole digital civilisations, in any genre, that anyone can
build on, and worlds that live on after the people who made them have gone.**

*Ready Player One* imagined many worlds that people live, work and tell stories in. It also imagined
them all inside one company's system, so whoever controlled the company controlled everything.
Questless takes the first idea and designs out the second: many worlds, many owners, open rules.

Labels used below:

| Label | Meaning |
|---|---|
| **Built** | In the engine today, at the scale of one town of about 100 characters |
| **Planned** | A milestone in the [roadmap](ROADMAP.md), with its number |
| **Backlog** | Listed in the roadmap, not scheduled |
| **New** | Proposed here (W1 to W28). Some grow out of an earlier idea, which is named |

## 1. The first principle: a world outlives its studio

When a studio switches off an online world today, everything people built there usually goes with
it. Over 1.29 million people signed the
[Stop Destroying Videogames initiative](https://citizens-initiative.europa.eu/news/european-commission-replies-stop-destroying-videogames-initiative-2026-06-16_en),
part of the Stop Killing Games campaign. In June 2026 the European Commission
[declined to propose a law](https://www.lewissilkin.com/insights/2026/06/24/european-commission-stops-short-of-imposing-mandatory-requirements-following-citi-102n4yy)
and chose to start talks on a voluntary code of conduct.

Communities will go a long way to save a world. *City of Heroes* closed in 2012, fans kept it alive
on private servers, and one of those groups finally
[received a licence in January 2024](https://pcgamer.com/games/mmo/celebrating-the-20th-birthday-of-city-of-heroes-an-mmo-resurrected-by-the-people-who-loved-it-enough-to-bring-the-game-back-for-good).
It shouldn't take secrecy, luck and more than a decade.

**A Questless world should be something a community can keep, not a service it borrows.** That takes
five things, all much easier to plan on the first day than on the last:

| What survives | How | Status |
|---|---|---|
| **The rules** | The engine is open source, and its MIT licence already lets anyone run and change it | Built |
| **The history** | The world can be rebuilt exactly from its starting file and a log of what players did. An [ark](OUTLIVING.md) carries both in one file, with the engine they ran on | Built for single worlds |
| **The people** | Each player holds a key that proves which character is theirs, and it opens their place in any copy | Built. Checking for personal data is planned: M42 |
| **The right to continue** | The [founding promise](OUTLIVING.md) says from the start who may run the world, and on what terms | Built. The rest of the charter (W19) is new |
| **Someone to look after it** | A named successor, a community trust or an elected council, with rehearsals (W23) | Built for named successors and anyone else, with a drill |

Some honest gaps. Saves made with v0.1.0 don't load on today's version. An ark gets round that by carrying
its own engine, which needs a Python that still runs it. An archive also doesn't pay for servers or moderators.
And a studio that uses this engine can still keep its own art, story and server code closed. The
licence doesn't force this principle on anyone, so the founding promise is public, and
players can read it before they join.

## 2. Who this is for

Solo and indie creators come first, because they can adopt something new soonest. Nothing here
should stop a large studio from using it.

| You are... | You bring | The world gives you |
|---|---|---|
| **A world creator** | A setting, its goods, places, peoples and laws | An economy and society that run between updates |
| **A storyteller** | Characters, pressures, themes | Real events with recorded causes to write from (W17) |
| **An engineer** | A client, a server, a new system | Rules that conserve value, replay exactly and explain themselves |
| **A teacher or researcher** | A question | The same world, run twice, with one thing changed |
| **A player** | Your time and judgement | Work that matters because someone in the world needs it |

A creator shouldn't need everything on this page. A good first world has one town, one scarce
good and one institution people argue about.

## 3. What makes a system worth adding

Economy, law, politics, logistics and security are only interesting when they affect each other.
A new system earns its place if it can answer five questions:

1. **Who needs it?** Someone in the world is worse off without it.
2. **Who pays?** The money or goods come from an account that really holds them.
3. **How does it fail?** Banks run out of cash, courts get it wrong, bridges fall down.
4. **Where does a beginner start?** There's a useful job on the first day.
5. **What does someone understand afterwards?** It should be true outside the game too.

### One event, many kinds of work

A harbour crane collapses. This is the kind of chain the whole design aims for:

| What happens | Who gets involved | What they work out |
|---|---|---|
| Ships queue and food runs short | Dockers, hauliers, planners | Which cargo goes first, and by which other route |
| Prices rise | Traders, the town council | Whether to cap prices, and what a cap would cause |
| The insurer refuses to pay | Lawyers, inspectors, a court | Whether skipped maintenance counts as negligence |
| Someone forged the inspection certificate | Investigators, record keepers | How the seal was copied, and how to stop it next time |
| The council needs money for a new crane | Voters, lenders, engineers | Borrow, tax or sell a stake, and who carries the risk |
| A new crane standard is proposed | Engineers, rival ports | Whether everyone should build to the same size |
| The story is told | Reporters, historians, storytellers | What really caused it, checked against the record |

Nobody wrote this as a quest. Today's engine can produce the first link (a shortage, its cause and
a funded job). The rest needs the systems below.

## 4. The systems, and what people do in them

| System | On your first day | At the scale of a civilisation | What you learn | Status |
|---|---|---|---|---|
| **Economy and trade** | Fill a shortage for pay | Run an exchange, set monetary policy | Prices, incentives, inflation | Built: markets, prices, funded jobs, optional guild loans. Planned: M17, M18, M20 |
| **Supply chains and logistics** | Haul one load | Plan a network that survives losing any one link | Bottlenecks, buffers, resilience | Built: limited haulage. Planned: M34, M35, M61 |
| **Law** | Sign and keep a contract | Write a legal code, sit on an appeal court | Evidence, rights, precedent | Planned: M29. Built, off by default: land and mine claims (M60) |
| **Politics** | Vote on a local rule | Draft a constitution, hold a coalition together | Representation, trade-offs, legitimacy | Built, off by default: legitimacy (M48). Planned: M32 |
| **Diplomacy** | Carry a message | Negotiate a treaty and enforce it | Interests, trust, deterrence | Planned: M39 |
| **Security** | Guard a road, spot a fake seal | Protect a nation's records, routes and institutions | Threat modelling, fraud, trade-offs with freedom | Planned: M19, M30. New: W11, W12 |
| **Mathematics** | Work out the cheapest route | Prove a better schedule for the whole port | Optimisation, probability, game theory | Planned: M37. New: W5, W10 |
| **Science** | Repeat someone's measurement | Discover a law of nature nobody has written down | Hypotheses, controls, replication | New: W4 |
| **Engineering** | Repair a pump | Keep a city's infrastructure from failing | Systems, safety margins, maintenance | Built in part: a quest's causes exported as a graph (M55). New: W7, W16 |
| **Information and media** | Check a rumour | Run a newspaper or a statistics office | Sources, sampling, bias | Planned: M49, M70. New: W6, W8 |
| **Health and care** | Look after someone who is ill | Contain an outbreak without stopping trade | Epidemics, ethics, unpaid work | New: W9, W13 |
| **Education** | Learn a trade from a master | Found a university | Teaching, assessment | Planned: M62, M47 |
| **Ecology** | Log one tree | Govern a shared fishery for a generation | Commons, sustainability | Planned: M36 |
| **Culture and history** | Tell a story in a tavern | Curate the museum of a fallen empire | Interpretation, memory | Planned: M50, M51. New: W17, W18 |

**Play stays optional at every depth.** Someone who only wants to sail a ship should meet the law
as a harbour master, not as a form to fill in. Each system needs four depths: enjoy its effects,
do a job in it, run part of it, or redesign it.

## 5. Learning by doing

The world should teach the way a good apprenticeship does: a real job, a real consequence, then a
moment to understand what happened.

1. **Meet it.** A price triples and you want to know why.
2. **Do it.** You make a decision with something at stake.
3. **Explain it.** The world shows what caused what, and how it might have gone if you had acted
   differently (exact replay makes that possible).
4. **Use it elsewhere.** The same idea returns in a different setting, or with its real-world name
   and a real case.

What the research supports, from the abstracts of four meta-analyses:

- **Simulations can teach complex skills well.** Across 145 studies in higher education the average
  effect was large (Chernikova et al., 2020, *Review of Educational Research*).
- **Games teach more with support.** Adding instructional support improved learning, most of all
  for skills (Wouters & van Oostendorp, 2013, *Computers & Education*).
- **Active play and a mix of methods matter.** People learned more when the game made them active
  and when it supplemented other teaching (Sitzmann, 2011, *Personnel Psychology*).
- **Be careful with the claims.** Sitzmann found strong evidence of publication bias and Wouters
  found some. These studies looked at designed lessons, not open-ended MMOs.

So the design adds help and reflection to play, and measures what people learned instead of
assuming it. Subject tracks and example challenges are in [SKILLS.md](SKILLS.md). A record of what
someone did stays private unless they choose to share it (M45).

## 6. New ideas

None of these were built when this page was written. Each has a **first version** small enough to try early.

### Institutions

**W1. The institution kit.** A bank, court, university, insurer, newspaper and pirate crew are all
the same shape: a charter, a treasury, offices, duties, members and a way to fail. Build that one
shape well and creators can assemble any institution from data. The world enforces the charter, so
a treasurer can't spend what the charter forbids. Every charter must say what happens to people's
money when the institution collapses. It extends the backlog's executable guild charters.
*First version, built:* banks, courts, universities, insurers, newspapers and pirate crews from one charter format
([INSTITUTIONS.md](INSTITUTIONS.md)). Players can found
[guilds](GUILDS.md) that compete with the world's own.

**W2. The shadow seat.** A newcomer who wants to be a judge, mayor or central banker first makes
the same decisions on a copy of the world, with the same information as the real official. Later
both outcomes are compared in public. People qualify for power by showing judgement, and everyone
learns that a good decision can still have a bad result. *First version:* fork the town, let two
players set the same tax, and compare after 30 days.

**W3. Laws that state their purpose.** Each law names the problem it should solve, how that will
be measured, and when it expires. At the deadline the world publishes the numbers, and people must
renew, change or drop it. *First version:* one levy with a target and an end date. *Built:* any rule
players can vote on, with six things to aim at, and a replay that asks whether it was the law
([STEERING.md](STEERING.md#laws-that-say-what-theyre-for)).

### Knowledge

**W4. Unknown laws of nature.** Each world hides a few real relationships: which soil suits which
crop, how an alloy behaves in the cold, what a crystal does near a star. The rules are fixed and
discoverable, but not published. Players run experiments, publish results and get paid to repeat
other people's. A new world has new laws, so a wiki from another world only teaches the method.
*First version:* one hidden effect on harvests, with a contract for each independent replication.

**W5. The open problems board.** The world generates real mathematical problems from its own state:
route these 40 wagons, pack this freighter, schedule this port. Anyone can submit a solution, and
the engine scores it exactly. The best one is adopted, pays its author, and carries their name.
*First version:* the town's daily haulage plan as a public puzzle.

**W6. The statistics office.** Today's engine sees every fact. Real governments don't. Here,
officials see only estimates that somebody collected: a census, a price survey, a harvest count.
Surveys cost money, samples can be biased and figures can be faked, so policy can fail because the
numbers were wrong. *First version:* the town sets its levy from a sample, next to the truth.

**W7. Standards.** Towns use different weights, road gauges, coin purity and container sizes.
Agreeing on one makes trade cheaper and gives power to whoever wrote it. Rival standards compete,
and converting is expensive. *First version:* two gauges and a reloading cost where they meet.

### Movement and shared space

**W8. News as cargo.** Information travels at the speed of whoever carries it. A trader who knows
about a distant harvest first can act first. That creates couriers, signal towers, codes,
interception and honest uncertainty about what is happening far away. It extends M49, where
merchants already carry rumours. *First version:* prices from the next town arrive three days old.

**W9. Outbreaks that follow trade.** Illness spreads along the same routes as goods. Quarantine
saves lives and starves towns, so doctors, merchants and mayors need each other. Outbreaks must be
survivable and announced, never a punishment for being online. *First version:* a crop blight,
which teaches the same lesson with no sick people in it.

**W10. Rules for scarce space.** Docking windows, launch slots, radio bands and mana channels can't
be used by everyone at once. Players design how they are shared: auction, queue, lottery or rota.
Attack bots try to cheat each design before it goes live. *First version:* three ways to allocate
wagon space on a crowded road, compared on the same week.

### Security

**W11. Licensed red teams.** A town can hire players to attack its own defences within agreed
limits: slip a forged permit past the gate, find the treasurer who can steal unnoticed, ambush a
practice convoy. They are paid for a fix, not for damage. It teaches how defenders think and never
involves attacking the real servers or real people. *First version:* a bounty for getting a bad
claim past the town's checks, using the stress-test bots (M52).

**W12. Seals, keys and two signatures.** Institutions protect themselves with things players can
understand: seals that can be stolen and cancelled, two people needed to open a vault, records kept
in two places. Losing a key becomes a story with a recovery process, not a lost account.
*First version:* large guild payments need two officers.

### Society

**W13. Care that counts.** Raising children, nursing, teaching and hosting keep a society going and
rarely appear in its accounts. The world measures them, shows who does them, and lets people argue
about paying for them. *First version:* a second set of town accounts that includes unpaid work.

**W14. Different kinds of mind.** Some peoples need heat instead of food, live for 400 years, or
share one memory. Law, money and architecture have to work for all of them. It gives fantasy and
science fiction something only they can do: make fairness a practical design problem. It also gives
labelled AI citizens a legal place. *First version:* two peoples in one town, one needing food and
one needing fuel. Data-defined worlds (M33) let a whole world choose its daily need, but not yet two
at once.

**W15. Towns that split and merge.** A district can leave, and two towns can join. Someone must
divide the debts, the land, the court cases and the army. *First version:* split one town's
treasury and guilds under a negotiated agreement, with nothing lost or duplicated.

**W16. Works longer than one life.** A canal, a cathedral or a ship that takes generations to
arrive. No one who starts it will finish it, so plans, handovers and maintenance matter as much as
the building. It pairs with the backlog's dynasties. *First version:* a bridge that takes 300 days
and must survive a change of mayor.

### Stories

**W17. The story desk.** Storytellers search the world's history for real rivalries, betrayals and
near misses, each with its evidence. They can also add **pressure**: a hard winter, a stranger with
a claim, a rumour. They can't decide the **outcome**. Every pressure comes from a published budget
and is recorded, so players know what was authored and what happened by itself. It takes the backlog's
drama director and puts a person in the chair. *First version, built:* pressure from a published
budget ([STORY_DESK.md](STORY_DESK.md)), rumours that make people hoard, and a report of the ten most
dramatic true stories in a run. *Next:* strangers with a claim.

**W18. The travelling museum.** Objects keep their history: who made this blade and which famine
paid for it. Museums can lend exhibitions to other worlds, where the object arrives as a story
and a picture, never as a weapon. *First version:* an exported page for one item, with its evidence.

### Whole civilisations

**W19. The world charter.** Every world publishes one readable page: its laws of nature, who can
change the rules, how much notice people get, what is authored, what data is kept, and what happens
if it closes. Players can compare worlds before they move in, and worlds can check each other's
charters before they link. *First version:* a page generated from a scenario file. *Built so far:* two
parts of it, who decides what happens to the world ([STEERING.md](STEERING.md)) and what happens if it
closes ([OUTLIVING.md](OUTLIVING.md)).

**W20. The family tree of worlds.** A world can be handed on, copied, revived from its archive or
used as the seed of a new one. Each descendant records its parents and the point where it split, so
credit follows the work and no copy can pose as the original. It joins M54's inherited institutions
and M77's archives. *First version:* a `parent` record in a scenario, checked by hash. *Built so far:* a
world that changes hands records who took it over and the state it was in ([OUTLIVING.md](OUTLIVING.md)).

**W21. Ages.** An invention can change which rules are possible. Printing makes news cheap,
refrigeration moves farms away from cities, and faster ships make distant rivals into neighbours.
Players decide what to fund and must rebuild institutions made for the last age. *First version:*
one discovery that halves spoilage or travel time, and a record of who gained and lost.

**W22. Civilisation laboratories.** Many worlds run the same experiment, such as a land tax or two
competing currencies, with a plan published before it starts. Agreement across very different
worlds is more convincing than one good run. Results say something about these worlds first, and
about the real one only after testing against real data (M80). People are told before they join
a world that is part of an experiment. It extends the backlog's transparent experiments. *First version:* one policy tested on every scenario in this repo.

**W23. The handover drill.** Once a year, a world practises losing its studio. Someone outside the
company restores the archive, runs the world for a day and publishes what broke. If the studio
misses an agreed number of check-ins, the charter's successor may start the public copy. It extends
M77's automatic drill to the people and powers involved. *First version:* one contributor restores
another's world using only the archive and the instructions in it. *Built so far:* the archive, the
check-ins, and `questless ark drill`, which runs on every change to Questless ([OUTLIVING.md](OUTLIVING.md)).

**W24. Power that moves to the citizens.** A new world is run by its makers. As it matures, chosen
powers pass to the people who live there: first local rules, then taxes, then the charter itself.
Each step has a date or a test, published in advance. The operator keeps only what law and safety
require. *First version:* players vote on one setting, inside limits the creator chose. *Built so far:*
power over events, and over taxes and laws where the creator allows it, inside published limits and with
rights no vote can remove. A world can pass from its studio to a vote on a published day
([STEERING.md](STEERING.md)). The vote itself, and the rest of the charter, can't be voted on yet.

### Life in the world

**W25. Inhabitants with lives of their own.** The world's characters have families, memories,
businesses and careers that carry on when nobody is logged in. You may come back to find that the
apprentice you trained is now the mayor. Rules decide what they do, and an AI may give them a voice.
AI-run citizens are always labelled. It extends the backlog's NPC memory and favours. *First version:* characters who remember who helped them, and
trade with those people first.

**W26. One world, many doors.** A captain in VR, a planner on a laptop, a trader on a phone and a
class on a shared screen are all in the same place, doing jobs that suit what they have. No door
gives more power than another, and one-switch play (M71) is one of the doors. *First version:* one
town served to a map view and a text view at the same time.

**W27. A world with an attic.** Worlds collect decades of laws, maps, ruins and letters. Finding the
right one is a profession, and an old treaty in a flooded archive can decide a modern court case.
Forgetting is part of the design, as in M51. *First version:* a searchable record of one long run,
with some of the pages missing.

**W28. Questions larger than one lifetime.** Each world has a few mysteries that no player can solve
alone and no developer has to patch in. Why did the previous civilisation fall? What is the sky made
of? Clues are spread over places, professions and, one day, linked worlds. *First version:* one
hidden cause behind three unrelated-looking events.

## 7. The 2030s and the 2040s

These are informed guesses. The useful part is what each one asks us to build now.

| | The 2030s | The 2040s | What to build now |
|---|---|---|---|
| **Who makes worlds** | Small teams on shared open parts | Schools, towns, families and fan communities | Worlds defined in data files |
| **Who runs them** | Studios, with a published charter | Citizens, trusts and successors | Charters, archives and handover drills |
| **Who lives there** | People, rule-based characters and labelled AI citizens | Families of characters with generations of history | Rules that treat all of them alike |
| **How they connect** | A few careful links between friendly worlds | Leagues of worlds with their own diplomacy, and no central owner | Ports, limits and a public message format |
| **What people learn** | Subjects met through play, with reflection | A long private record of real work, shared by choice | Evidence attached to every action |
| **What a world is for** | Entertainment first | A place to live part of a life, test ideas and keep a culture | History that can be checked and kept |

A world opened in 2032 could be fifty years old in 2082. The most ambitious choice today is a
plain one: file formats, rules and records that somebody else can still read then.

## 8. What to try first

My recommendation is these four, because each works in a single town, helps an indie creator, and
makes later ideas easier:

1. **W1, the institution kit.** Most of this page needs institutions, so this avoids coding each
   one by hand.
2. **W17, the story desk.** It uses evidence the engine already records and gives storytellers a
   reason to care now.
3. **W2, the shadow seat.** Exact replay already makes it possible, and few games could copy it.
4. **W6, the statistics office.** It turns the engine's hidden perfection into politics.

Alongside them, start **W19, the world charter**. It's mostly writing, needs no new engine work, and
puts the first principle in front of creators from the start.

The four engine ideas come after worlds defined in data files (M33), which almost everything here depends
on.

## 9. What could go wrong

- **It could feel like work.** Every system needs a version that is fun with no spreadsheet open.
- **Everything at once would be unplayable.** Creators switch systems on one at a time.
- **Power sticks.** Old players and rich institutions will write rules that favour themselves. Terms,
  audits, expiry dates and help for late joiners (M58) push against that.
- **Real harm can hide inside play.** Persecution, exploitation and scams need limits set outside
  the game, by people, and no in-world vote can remove them.
- **A model isn't the world.** A policy that works in a town of 100 characters is a question to ask
  about reality, not an answer.
- **Size is unproven.** The engine is one town today. Anything about millions of people is a goal.
