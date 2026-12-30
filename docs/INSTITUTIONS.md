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

So a university that also lends to its students' town is one table with `courses` and `loans`. A
name like "bank" means nothing to the engine; only the duties do.

**`if_it_fails` can't be left out.** `pay_first` lists everyone whose money it holds (`savers`,
`students`), in the order they're paid from what is left. `remainder` says who gets anything after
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

The amount asked for covers the hole in its books plus ten days of wages. It's read again every day,
so it can go up or down while the appeal is open.

`sim.support` still gives coin as a gift, at any time.

We ran `bank_run.toml` on 20 seeds with a player who puts in all the coin they have (600) whenever
the bank asks. It failed on 16 without help. With help it survived to day 240 on 5 of those 16, and
on 2 more the savers got everything back. Savers' losses were lower on 15 of the 16, and there were
none either way on the last. **Rescuing this bank is closer to charity than to business:** the
player was paid back in full, with the 20%, on only 1 of the 16.

The dashboard shows appeals at the top of the quest board, and each institution's books under
**Institutions**.

## The world's law

`[chartering]` limits what any charter may say, whoever writes it, and sets how careful people are
with their money. Everything has a default, so you can leave it out.

| Setting | Default | Meaning |
|---|---|---|
| `players_may_found`, `max_per_player`, `min_treasury` | true, 3, 100 | Who may start one, how many at once, and with how much |
| `min_wage`, `max_loan_fee` | 1, 0.25 | Least wage and dearest loan |
| `max_court_fee`, `min_protected` | 20, 20 | Most a court may charge, and least coin it must leave someone |
| `max_days` | 365 | Longest any term in a charter may run |
| `max_learning`, `max_class`, `max_skill` | 0.02, 10, 1.5 | Most skill a full day of study can add, largest class, and the ceiling |
| `rescue_premium`, `rescue_days` | 0.2, 30 | A rescuer's thanks, and the soonest they're paid back |
| `rescued_keep` | 0.8 | Least share of savings a bank keeps until its rescuers are paid |
| `untaxed` | 1000 | An institution's own money above this pays the town's levy |
| `save_above`, `save_share`, `withdraw_below` | 150, 0.1, 60 | When people save and when they take savings out |
| `payback_days` | 120 | How soon a course must earn back its cost before anyone signs up |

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

- Staff are characters who do it on top of their usual job. Players can't be the judge or teller.
- Rulings follow a fixed rule. There are no arguments, appeals or juries (M29).
- Courts hear only overdue loans, not abandoned quests or disputes between players.
- Guilds aren't charters yet, and there are no insurers, newspapers or pirate crews.
- Appeals ask only for coin. A bank can't ask you to get its borrowers working again.
