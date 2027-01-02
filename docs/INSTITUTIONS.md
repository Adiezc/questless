# Build a bank, a court or a university

An institution in Questless is a **charter**: a short table that says what it does, who works
there, what it may do with people's money and what happens if it fails. You pick the parts, and
the engine holds the institution to them. You don't need to write any Python.

This is a first version of idea W1 in [WORLDS.md](WORLDS.md). The worked examples are
[`chartered_town.toml`](../scenarios/chartered_town.toml), where a bank, a court and a university
get through a year, and [`bank_run.toml`](../scenarios/bank_run.toml), where the bank collapses.

```bash
uv run questless run scenarios/chartered_town.toml --brief
uv run questless run scenarios/bank_run.toml          # with the news from each institution
```

## A charter

```toml
[institutions.bank]
name = "Riverside Savings Bank"
treasury = 800                       # the founder's money
staff = { title = "teller", seats = 1, wage = 1 }
deposits = { fee_share = 0.25 }
loans = { limit = 200, fee = 0.1, days = 30, repay_share = 0.5, keep_share = 0.4 }
if_it_fails = { grace_days = 5, pay_first = ["savers"], remainder = "town" }
```

**Every charter has** a `name`, a `treasury`, `staff` and `if_it_fails`. It can also have a
`town_grant`, coin a day from public money, which stops whenever the town is below its reserve.

**It needs at least one duty**, and can have several:

| Duty | What it does | Settings |
|---|---|---|
| `deposits` | Looks after savings | `fee_share`: share of loan fees passed on to savers |
| `loans` | Lends to people who can't afford to work | `limit` per person; `fee` on the loan; `days` until due; `repay_share` of each day's gain; `keep_share` of savings never lent; `write_off_days` before giving up if no court rules |
| `hearings` | Rules on overdue loans | `per_day` cases per judge; `fee` for costs; `protects`: coin always left to the borrower; `order_days` to pay the rest |
| `courses` | Teaches, so people produce more | `tuition`; `days`; `skill_gain`; `places` per teacher; `study_share` of the working day |
| `cover` | Insures people against losing their work | `premium` a week; `pays` for each day out of work; `most_days` in one bad spell; `wait_days` after joining before a claim |
| `news` | Checks rumours and sells what it found | `price` of a report; `check_days` of one reporter's work to check a rumour |
| `raids` | Robs goods on their way to market | `reach`: units one member can stop a day; `ransom`: share of what goods are worth that buys them back |

So a university that also lends to its students' town is one table with `courses` and `loans`. A
name like "bank" means nothing to the engine; only the duties do.

**`if_it_fails` can't be left out.** `pay_first` lists everyone whose money it holds (`savers`,
`students`, `members`), in the order they're paid from what is left. `remainder` says who gets anything after
that, `town` or `founder`.

## What the engine enforces

- **Wages and tax never come out of customers' money.** An institution's own money is its cash
  plus the loans owed to it, minus savings and tuition for days not yet taught. Wages stop when
  that runs out. Only loans that go bad can eat into what customers are owed, and a check proves
  it every day.
- **Lending stops at `keep_share`.**
- **Unpaid staff don't work**, so a court with no money hears no cases.
- **Nobody judges a case it brought.** A bank with its own `hearings` needs another court.
- **Savings still count as wealth**, for the levy and for inequality figures.

## How each one can fail

An institution is in trouble on any day it can't pay staff, can't pay a saver who asks, or owes
more than it has. After `grace_days` in a row it fails.

- **A bank** fails when bad loans use up its own money. Once its books don't cover its savers, they
  all ask for their coin at once. Its loans are still collected afterwards, and savers are paid as
  the coin comes in.
- **A court** fails when public money stops and costs don't cover the judge. Its cases go back to
  the lenders, who can only write the debts off.
- **A university** fails when nobody can afford the course, or it isn't worth the price. Students
  get back the tuition for days not taught. What people learned stays with them.
- **An insurer** fails when too many members claim at once. One person's bad luck is easy to share
  out. A mine collapse is everybody's bad luck on the same day.

`questless run` prints why, from the institution's own books:

```
Day 133: Riverside Savings Bank lost 171 coin on bad loans in 60 days.
Day 133: Riverside Savings Bank had to turn savers away, 3389 coin short.
Day 133: Riverside Savings Bank couldn't pay 5 coin of wages over 5 days.
Day 133: Riverside Savings Bank owed more than it had: its own money stood at -59 coin.
Day 133: Riverside Savings Bank failed after 5 days in a row of missed obligations.
```

## Players can found them too

The player's `found` action takes the same table and spends the player's own coin:

```python
sim.found("harbour_bank", {
    "name": "Harbour Bank",
    "treasury": 300,
    "staff": {"title": "clerk", "seats": 1, "wage": 1},
    "deposits": {"fee_share": 0.5},
    "loans": {"limit": 100, "fee": 0.1, "days": 20, "repay_share": 0.5, "keep_share": 0.3},
    "if_it_fails": {"grace_days": 5, "pay_first": ["savers"], "remainder": "founder"},
})
sim.support("bank", 600)       # give any open institution coin, for example during a run
sim.close("harbour_bank")      # customers are paid first, then the founder
sim.institutions()             # the books
sim.institution_news("bank")   # what happened, as sentences
sim.why_failed("bank")
```

## Appeals: when one asks for help

An institution in trouble doesn't fail in silence. When its money is about to run out, or as soon
as it misses a payment, it posts an **appeal**: how much it needs, why, and roughly when it expects
to fail.

```python
appeal = sim.appeals("open")[0]
sim.explain_appeal(appeal.id)      # the reasons, read from its books
sim.rescue(appeal.id, 200)         # all of it, or part
sim.without_help("bank")           # what would have happened by today without your coin
```

Answering is a risk, because an institution that is out of money can't lock a reward away first.

- **If it recovers,** the rescuer gets the coin back and 20% on top, after 30 days at the soonest
  and only from money it can spare.
- **If it fails,** customers are paid first and rescuers get what is left.
- **A bank that asked for help makes no new loans** until its books are sound. After that, and
  until its rescuers are paid, it makes no loan that would leave less than 80% of savings in the vault. Without that, a rescue mostly paid for
  the next round of bad loans and savers lost about half as much again.

The amount asked for covers the hole in its books plus ten days of wages. For an
insurer the hole includes claims it hasn't paid and ten more days of claims at the recent rate. It's
read again every day,
so it can go up or down while the appeal is open.

`sim.support` still gives coin as a gift, at any time. If the institution closes, what's left of gifts
from anyone but its founder goes to the town.

We ran `bank_run.toml` on 20 seeds with a player who puts in all the coin they have (600) whenever
the bank asks. It failed on 16 without help. With help it survived to day 240 on 5 of those 16, and
on 2 more the savers got everything back. Savers' losses were lower on 15 of the 16, and there were
none either way on the last. **Rescuing this bank is closer to charity than to business:** the
player was paid back in full, with the 20%, on only 1 of the 16.

The dashboard shows appeals at the top of the quest board, and each institution's books under
**Institutions**.

## Take a job in one

A player can hold a seat at an institution and make its decisions, inside its charter.

```python
sim.take_post("court")             # returns the job's title, "judge"
for q in sim.agenda():             # today's questions, with the facts and the usual rule
    print(q["id"], q["name"], q["facts"], q["usual"])
sim.decide("case:bank-0004", "rule", pay_now=20, days=14)   # at most 20 now
sim.step()
sim.post_record("court")           # beside a replay where the usual rule decided
```

| Duty | What you decide | Limits |
|---|---|---|
| `hearings` | The most a borrower pays now, and how many days until the rest is written off | Never more than the usual rule would take, or longer than the charter gives |
| `loans` | Who is turned down, by name, or anyone you haven't decided on (`loan:others`) | You can refuse a loan, but not make one the charter wouldn't |
| `courses` | Who gets the free places | Only people who want one and can pay |
| `cover` | Who is refused insurance | You can't refuse a claim. Someone refused doesn't ask that insurer again |
| `news` | Whether a checked story is printed tonight | You can hold it back, a day at a time, and are paid for the first. Its figures are brought up to date each night. You can't print anything the reporters didn't find |
| `raids` | Which goods to leave alone today | You can't rob more than the crew could anyway, or join a crew unless the world allows it |

- **You're paid for days when something you decided was carried out.** The person whose seat you
  took stays on as your deputy. On any other day the deputy does the work by the usual rule and
  keeps the wage, so a seat you never use changes nothing.
- **The agenda is a morning view.** People may pay, borrow elsewhere or change their minds before
  evening. It includes loans that may come to court tonight if they aren't paid first (`filed` is
  false), because most cases are filed and heard the same evening.
- **Fewer days is the gentler ruling.** What a borrower hasn't paid by then is written off, and the
  lender loses it.
- **You can't judge a case you have a stake in**, from a bank you founded or one that owes you coin
  for a rescue. The deputy hears it.
- **One post at a time.** You lose it if the institution closes.
- **Decisions last one day.** A judge still hears only `per_day` cases, in the order you
  decided them.

`post_record` compares only the institution's own work, such as coin never repaid. It leaves out
hunger and other town-wide figures, because in our tests they swung both ways by more than any
decision could explain: a small change early on can tip the whole town.

## An insurer, and who it leaves out

[`insured_town.toml`](../scenarios/insured_town.toml) has a mutual: members pay 1 coin a week and
get 6 a day when they've made less than half their usual amount over the last week. The usual amount
is fixed when a bad spell starts, and starts afresh when someone changes trade. Someone who held
back because their goods weren't selling can't claim.

- **People join if the premium looks worth it,** judging by how often they've been out of work and
  what they'd really lose. Short cover and a long wait count against it. If several insurers are
  worth it they pick the best value, and nobody is insured twice.
- **Whoever can't pay a premium loses their cover.** If the insurer owes them more than the premium,
  it's taken off that instead.
- **When there isn't enough for every claim,** everyone owed gets a share, and the rest is still owed.
- **Someone who has used up `most_days`** pays no premium until they're back at work.
- **When it closes or fails,** claims and rescuers are paid first. Then members get back the premiums
  they paid beyond what they claimed, and only then does the founder or town get anything. Otherwise
  founding an insurer and closing it early would be free money.

It grows richer for 60 days. Then the mine collapses. We ran each version on 10 seeds for 240 days:

| Version | Insurer failed | Claims never paid (average) | Members on day 60 (average) |
|---|---|---|---|
| As it is | 10 of 10 | 576 coin | 51 |
| Four times the starting money | 10 of 10 | 692 coin | 51 |
| A third off the payout | 10 of 10 | 418 coin | 51 |
| A player works there and refuses every miner | 7 of 10 | 45 coin | 35 |
| The player refuses miners and blacksmiths | 0 of 10 | 0 coin | 34 |

**Rescuing this insurer once doesn't save it.** Its appeal asks for ten days of claims, and the mine
is down for 40. On 6 seeds a player who answered one appeal in full lost all of it within 15 days.
Answering every appeal kept it open on the 3 seeds we tried, and cost about 2,500 coin.

More starting money only bought a week. Refusing the miners wasn't enough either: blacksmiths work
with the miners' ore, so the trouble reached them too. Turning both trades away saves the insurer,
and leaves out the people who most needed it. The engine doesn't say which is right. That's the
decision the job is about.

## A newspaper, and what it's worth in a quiet year

[Rumours](STORY_DESK.md#spread-a-rumour) make people hoard whether or not they're true. A newspaper
finds out. Its reporters compare what the town made of the good since the talk began, for at most a
week, with what it made before. If that's at least 80%, there's no shortage, and whoever reads so goes
back to keeping their usual stock. If it's less, the paper says that instead, and its readers hoard
on. Whoever didn't buy it knows nothing either way.

However many reporters it has, it needs three days of output from after the talk began. If a good is
made in such small numbers that a shortfall could be luck, it prints nothing until the figures are
clear. Quests blame only the talk that people acted on.

People buy a report if it costs less than `news_share` of the coin the rumour would tie up for them.
So nobody buys a paper when nothing is being said, and people with little coin are the last to know.

[`gazette_town.toml`](../scenarios/gazette_town.toml) has two rumours of a bad harvest, one false and
one true. These are averages over 30 seeds for the false one, which lasts 20 days. Food cost 3.50
before it began.

| Version | Highest food price | Hungry days (all people) | People who read the story |
|---|---|---|---|
| No newspaper | 4.80 | 38 | 0 |
| As it is: 1 coin, checked in 3 days | 3.94 | 11 | 100 of 100 |
| Checking takes 10 days | 4.32 | 38 | 100 |
| A report costs 3 coin | 4.53 | 11 | 69 |
| The editor holds the story back | 4.80 | 38 | 0 |

- **A false rumour does much less harm when somebody checks it,** as long as the check is quick and
  most people can afford the paper.
- **What it does to a real shortage isn't clear.** In the true one, the paper as shipped had 56 more
  hungry days than when the editor held the stories back (7%, standard error 18). With a 10-day check
  there was no difference, and with a dearer paper there were fewer. We don't know why.
- **A paper dies in a quiet year.** It earns only when there is talk to check. Without rumours it
  failed in all 30 runs, and wouldn't be there for the next one. A `town_grant` of 2 coin a day kept
  it open in all 30. Then the town pays for it.

It has limits:

- A story isn't checked again once it's printed, so if the harvest fails after the paper said all was
  well, its readers are the last to stock up.
- It compares with the month before the talk, so a harvest that failed long before counts as normal.
- It checks only rumours, not what other institutions do.
- A paper won't check talk that a player started directly if a player founded the paper. But in a
  world where [anyone can spread a rumour](STEERING.md), nobody knows who started it, so a founder can
  sell the answer to their own.

## A pirate crew, and why it shouldn't be too greedy

A crew is an institution like the others: a treasury, seats, wages and a way to fail. Its duty is to
rob goods on their way from the farms and the mine.

- **Guards save some of it.** Each one who is fed and armed keeps `watch` units a day safe. A hungry
  guard saves less, and one without a usable weapon saves nothing. With several crews about, the guards are split between
  them.
- **Owners can buy the rest back** for `ransom` of what it's worth. They keep their usual reserve of
  coin whatever happens, so some can't pay.
- **What isn't bought back leaves the town,** and quests that follow from the shortage say so. The
  crew sells it for whatever coin outside traders have, which is often none.
- **The crew keeps its starting coin and shares out the rest every night,** equally. A founder gets
  back at most what they put in. A player with a seat gets the day's wage, and their deputy keeps the
  share. The founder gets no wage for a seat, and on a day when no hand could be paid, the takings go to the town.
- **It can't have other duties.** Otherwise people's premiums and loans would end up among the spoils.
- **The poorest people join** when it starts, and never guards. They keep their usual jobs, and nobody robs their own
  shipmates.
- **Nobody is asked to rescue one.** If it can't pay wages for `grace_days` it breaks up.

[`pirate_road.toml`](../scenarios/pirate_road.toml) has a crew of five. We ran each version for 200
days on 20 seeds, and compared each with the same seed without a crew. Standard errors are in brackets.

| Version | Hungry days (all people) | Output | Carried off | Ransom paid | Crew broke up |
|---|---|---|---|---|---|
| No crew | 356 | 23,883 | 0 | 0 | - |
| As it is: ransom is half the value | 1,680 more (317) | 20,577 | 681 units | 21,376 coin | 0 of 20 |
| Ransom is a fifth of the value | 281 more (96) | 23,338 | 84 | 8,760 | 0 of 20 |
| Ransom is the full value | 3,542 more (160) | 17,682 | 1,172 | 14,358 | 20 of 20, on days 112 to 164 |
| No ransom: it takes everything it can | 59 fewer (16) | 24,838 | 598 | 0 | 20 of 20, on day 21 |
| Half ransom, and guards twice as good (`watch = 1`) | 23 more (7) | 23,862 | 6 | 10,265 | 0 of 20 |

- **A crew that asks for less lasts longer.** Asking full price emptied everyone's pockets, and then
  there was nobody left to rob. It shared out 13,287 coin before it broke up. At half price the crew
  shared out 19,387 and was still going.
- **Pure theft doesn't pay here,** because outside traders have no coin to buy the loot. That crew
  broke up in three weeks. The town was slightly less hungry afterwards, and we don't know why.
- **Trouble feeds itself.** Robbed miners can't afford tools, so there's less ore and fewer weapons, and
  guards without weapons save nothing.
- **Better guards are worth a great deal.** Doubling what each one saves removed almost all the
  extra hunger.

A player can join the crew and have it leave food alone, or arm the guards by taking the town's quests
for weapons. Neither is measured here. In a world with `[quests.guard]` players are also
[paid to guard the road](QUESTS.md#guard-the-road).

## The world's law

`[chartering]` limits what any charter may say, whoever writes it, and sets how careful people are
with their money. Everything has a default, so you can leave it out.

| Setting | Default | Meaning |
|---|---|---|
| `players_may_work` | true | Whether players may hold posts |
| `players_may_raid` | false | Whether players may found a pirate crew or work in one. A scenario can have crews either way |
| `max_reach` | 60 | Most units a day that crews can stop. If several could stop more between them, they share it |
| `watch` | 0.5 | Units a day one fed, armed guard keeps safe from raids |
| `players_may_found`, `max_per_player`, `min_treasury` | true, 3, 100 | Who may start one, how many at once, and with how much |
| `min_wage`, `max_loan_fee` | 1, 0.25 | Least wage and dearest loan |
| `max_court_fee`, `min_protected` | 20, 20 | Most a court may charge, and least coin it must leave someone |
| `max_days` | 365 | Longest any term in a charter may run |
| `max_learning`, `max_class`, `max_skill` | 0.02, 10, 1.5 | Most skill a full day of study can add, largest class, and the ceiling |
| `rescue_premium`, `rescue_days` | 0.2, 30 | A rescuer's thanks, and the soonest they're paid back |
| `rescued_keep` | 0.8 | Least share of savings a bank keeps until its rescuers are paid |
| `untaxed` | 1000 | An institution's own money above this pays the town's levy |
| `save_above`, `save_share`, `withdraw_below` | 150, 0.1, 60 | When people save and when they take savings out |
| `feared_risk` | 0.05 | Least share of days people expect to be out of work, when they weigh up insurance. Rescuers of an insurer are repaid only from what is left after a month of claims at this rate |
| `max_dues` | 0.2 | Largest share of a day's gain [a player's guild](GUILDS.md) may take |
| `news_share` | 0.05 | Share of the coin a rumour would tie up that people pay to know if it's true |
| `payback_days` | 120 | How soon a course must earn back its cost before anyone signs up. Insurance is worth less the more of this time its wait takes up |

## What we measured

These are results from one small model town, not claims about real banks.

- **A calm year** (10 seeds, 365 days): no institution failed. Coin was shared more evenly than
  without them (Gini 0.29 against 0.45). Hunger didn't improve: 2.9 hungry people a day against
  2.6, with seeds between 1.9 and 3.8 across the two.
- **After a mine collapse** (20 seeds, 240 days):

| Town | Bank failed | Hungry people a day |
|---|---|---|
| No bank | - | 10.7 |
| `bank_run.toml` as it is | 16 of 20 | 7.5 |
| The same, with the better-funded bank | 8 of 20 | 6.8 |
| `bank_run.toml` without the court | 20 of 20 | 6.4 |

Even a reckless bank left the town better fed than no bank, because loans kept people working. The
court saved some banks by recovering debts. Going without it left savers with bigger losses, but no
more hunger.

## What this version doesn't do

- Characters on the staff follow the usual rule. Only a player can decide otherwise.
- There are no arguments, appeals against a ruling, or juries (M29).
- A player can't be hired, judged or dismissed for how well they do the job.
- Courts hear only overdue loans, not abandoned quests or disputes between players.
- Guilds have [their own kind of charter](GUILDS.md), not duties in this one.
- Pirates don't rob a player's caravans, and nobody hunts them down. The guards only protect the road.
- Appeals ask only for coin. A bank can't ask you to get its borrowers working again.
