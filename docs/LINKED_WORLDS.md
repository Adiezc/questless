# Linked worlds: joining worlds without breaking them

Status: two worlds can trade, in one program or [on two computers](#on-two-computers). The port, its limits
and the price brake are in the engine (`[port]`, section 4). News, visitors, shared events and treaties are still design. Part of the
[blueprint](BLUEPRINT.md); it develops milestone M72 (cross-game federation).

**The goal:** a fantasy valley and a space station, made by different people with different rules,
can trade, visit and share a crisis. Each one is still itself afterwards, and still works if the
other disappears.

**The short answer:** never merge two worlds, and never trust one. Give each one a **port** with
limits of its own. A partner can only answer what the port asked for. It can't change a rule, move
coin or touch anything behind the port, and whatever it claims, the most it can cost you is set in
advance.

## 1. Four promises to every world

1. **Your rules stay yours.** Nothing from outside changes your laws, physics or prices directly.
2. **Your losses are limited in advance.** All partners together can never have more from you than
   they gave, plus the `trust` you set. That holds however many of them lie.
3. **You can always leave.** The world keeps running from the moment a link closes.
4. **Your history stays yours.** You can replay and check your world without your partner's help.

A link that breaks any of these isn't finished, however exciting it is.

## 2. What earlier attempts teach

| Attempt | What it shows | What we take from it |
|---|---|---|
| **Dust 514 and EVE Online** | A console shooter tied to a PC MMO closed in 2016. Its maker says [being on PlayStation 3 only was the mistake](https://pcgamer.com/ccp-knows-dust-514-should-never-have-been-a-console-exclusive-if-we-had-been-on-pc-the-whole-time-the-game-would-literally-be-alive) | A world must be good alone; the link is extra |
| **EVE Vanguard and EVE Online** | The new link keeps the shooter's economy [separate from EVE's, with no fixed exchange rate](https://knowledge.edge-online.com/p/it-s-about-finding-compelling-reasons-to-collaborate-why-fenris-creations-is-building-out-the-univer). The studio says the hard part is finding "compelling reasons to collaborate" | Separate economies, and a daily reason to use the link |
| **OpenSimulator's Hypergrid** | Independent virtual worlds that people can travel between. Visitors carry a separate ["suitcase"](https://ics.uci.edu/~lopes/opensim/HypergridReferenceGuide.html), so a foreign world never sees their full inventory | Take little with you, and expose nothing else |
| **Mastodon** | Independent servers talk to each other, and each can [limit or suspend another](https://docs.joinmastodon.org/admin/moderation/) | Every world controls its own links, by degrees |
| **IBC, a protocol between blockchains** | Goods are locked at home before a claim appears abroad, and one chain's fault [can't inflate the other's tokens](https://github.com/cosmos/ibc/blob/main/spec/app/ics-020-fungible-token-transfer) | Lock first and contain faults, with no blockchain or tokens |

## 3. How this fits with one megaserver

The [blueprint](BLUEPRINT.md) describes one shared world for every player. That is still the design
for the **inside** of a large world, where regions share one owner and one set of rules. Linking is
for worlds with **different** owners.

| | Regions in one world | Linked worlds |
|---|---|---|
| Owner and rules | The same | Different |
| Trust | Full | Limited, by design |
| Goods between them | One ledger system with goods in transit (M34) | Two separate ledgers, each with its own port |
| If one goes down | The world is damaged | The others carry on |

An indie creator can start with one town, link to a friend's, and never need a megaserver.

## 4. The port

```toml
[port]
name = "valley"       # what partners call this world
coin = 400            # what the port starts with, to buy with
share = 0.1           # most of a good's usual daily use that may come in, or go out, in a day
brake = 0.15          # how far from normal a price may be before trade stops pushing it further
trust = 300           # coin's worth that may be lost to partners, or taken on credit (see below)
trial_days = 30       # a new partner starts on trial, with
trial_share = 0.25    # this much of the limits
```

Only `name` is needed; the rest are the defaults. They are part of the world's rules, so they are
fixed on day 0. `share` and `trust` are for **all partners together**.

```python
from questless import Simulation, link

key = link.new_key()                                   # one for each link. Only the two owners have it
harbour.act("open_link", partner="valley", goods=["food", "tools"])
valley.act("open_link", partner="harbour", goods=["food", "tools"])
for _ in range(100):
    harbour.step()
    valley.step()
    link.exchange(harbour, valley, key)                # carries their letters, in one program
valley.port()                                          # the brake on each good, and every link
```

A world must be 30 days old before its first link, because that is when it measures **normal**: the average
price and daily use of each good over its last 60 days. Open it in a calm time. Trade never changes what
is normal. `take_stock` measures it again, but only after 30 days in which the port
traded nothing, and not while a letter that carries or asks for goods is unanswered.

### What the port does every morning

1. It offers what came from abroad to people who are short, at the day's price. Coin it has beyond what it
   started with goes to the people who haul.
2. If it's this world's turn to write, it buys what the partner asked for from people with plenty, and
   sends it with a letter: what comes with it, what this world would like next, and its prices.

Ports take turns, so a letter also says "yours came, and I took it". Until an answer comes, the goods
sent wait in a **hold** and are still yours. Closing the link brings them back.

Coins can't be compared between worlds, so a port compares goods with each other. If tools cost six loaves
here and three there, tools are dear here and bread is dear there, and both gain by swapping. Two
worlds that share only one good have nothing to swap.

### On two computers

[`questless serve`](GAME_API.md) carries the letters. Each world has its own server and its own save. To try it on one
computer, run `questless new harbour` and `questless new valley`, change the `seed` of one, and add to each `world.toml`:

```toml
[port]
name = "harbour"      # and "valley" in the other
```

```bash
questless serve harbour/world.toml --save harbour.json --port 8777
questless serve valley/world.toml --save valley.json --port 8778       # in another terminal

J='Content-Type: application/json'
for P in 8777 8778; do curl -X POST -H "$J" -d '{"days": 40}' localhost:$P/v1/step; done

# Harbour opens the link and is told the key, once. Its owner passes it on in private.
curl -X POST -H "$J" -d '{"goods": ["food", "tools", "iron_ore"]}' localhost:8777/v1/links/valley

# Valley opens it with that key, and says where Harbour is.
curl -X POST -H "$J" localhost:8778/v1/links/harbour \
  -d '{"goods": ["food", "tools", "iron_ore"], "key": "...", "url": "http://localhost:8777"}'
```

From then on the post goes by itself: after each day, and every 15 seconds in between. `GET /v1/port` shows
how the link stands, and under `post` when each partner was last heard from and what went wrong, if anything did.

- **Only one of the two has to be reachable.** A partner's letter comes back in the answer to yours, so give a `url` on
  one side and leave it out on the other. With both it works too. The post goes straight there and doesn't use a proxy.
- **Let days pass a few at a time**, or with `--day-every`. Thirty days in one step are thirty days with one letter.
- **Trade can take weeks to start.** Two towns as alike as these have little to swap until something goes wrong in one. In
  four tries the first goods crossed after 12 to 56 days. Until then `letter` going up in `GET /v1/port` shows that the link works.
- **A partner who is away costs nothing.** Your days pass as usual. The post tries less and less often, at most
  10 minutes apart.
- **Keys** are in a file beside the save that ends in `.links`, which only your user can read. They are never in
  the save or in an [ark](OUTLIVING.md), so if you move a world, move that file too. Move the one that ends in `.keys` as well:
  it has the key for your world's [seals](#they-keep-proof-of-each-others-past).
- **If a key leaks**, both owners close the link and open it again, which makes a new key. Don't use an old key
  again, above all not after starting a world again from day 0: old letters would fit.

**Over the internet, show the world one address.** `/v1/letters` is the only one that a partner needs. It asks for no token,
because every letter is signed, and it tells nothing to anybody without the key. Keep `questless serve` on your own computer
(the default) and put a web server with HTTPS in front that passes on that path alone. With
[Caddy](https://caddyserver.com):

```
harbour.example {
    reverse_proxy /v1/letters localhost:8777
}
```

Without HTTPS a letter can be read on its way, though not changed. It says what you send, what you would like and your
prices. Whoever copies one can also send it again, which changes nothing but is answered with your newest letter. With
HTTPS nobody can copy one.

### They keep proof of each other's past

With each letter a server sends a **seal**: a short code for every rule its world began with and everything that
happened there before today. Nobody can read any of that from it. The partner can't check it, but keeps it in its own
history, and its next seal covers that too. So whoever runs a world can't rewrite what happened there without every world it was linked to
holding proof of how it was.

Years later, with a [copy](OUTLIVING.md) of each:

```bash
questless ark check harbour.ark --witness valley.ark
# Up to day 410 this is the history that harbour told valley of at the time.
```

- **Get the two copies from different people.** Whoever has a copy of Valley can change what it says it heard, and nothing
  in the file shows that. So ask somebody who ran or played in Valley, never whoever gave you Harbour's copy.
- It compares **every** seal Valley kept, so changing the past and then going on as if nothing had happened shows too.
- It also says when Valley heard from Harbour **after** the copy ends, so a copy that leaves out the latest days shows. The same goes for letters that
  came without a seal, and for a Harbour that once started again.
- `GET /v1/port` has the newest seal of each partner as `past`. Anybody who plays in Valley can write Harbour's down and
  check it with `--seal`.
- If a partner goes back to an earlier day, or sends another seal for the same day, everybody in your world is told
  (`link.retold`). That can be honest: a server that had to go back to a backup does the same.
- **A seal that fits is strong evidence. One that doesn't is only a question**, because the witness could have been changed
  instead, or Harbour may have lost the key its seals are made with. Ask a second partner. It also says nothing about
  what Harbour did before the link, or about two owners who changed their worlds together.
- Two servers do this by themselves. `link.exchange`, for two worlds in one program, sends no seals. Both servers need a version
  that knows seals: an older one answers that the letter isn't from a partner.

### Why the first design changed

The first draft kept a stock in each port, and let a partner release only what was in it. Nothing could ever cross,
which is very safe, and also useless for long: a port of grain is refilled only by sending grain, so a
mining world and a farming world could never live off each other.

Now goods do leave one ledger and arrive in the other, and a balance takes the place of the stock. By its own
normal prices, a world never gives more than it got plus `trust`, and never takes in more than twice
what it gave plus `trust`. A partner who invents goods has put no more into your town than an honest
one could, and can take no more out of it. What is lost is that the two worlds' totals can't be added
up by anybody, because neither can look into the other.

### What happened when I tried it

[`experiments/linked_worlds.py`](../experiments/linked_worlds.py) links two towns on day 60, and one of them,
Valley, has a drought from day 90. It ran on 10 seeds for 240 days. Gaps are from the same Valley with no
link. [The full results](../experiments/results/linked_worlds.md) have more columns.

| Case | Units sent | Units taken | Traded past the brake | Food price, largest gap on a day: median seed | Worst seed |
|---|---|---|---|---|---|
| No link, but a player buys one unit of food | | | | 4% | 13% |
| Port open, never used | 0 | 0 | 0 | 0% | 0% |
| Honest partner | 25.5 | 68.5 | 0 | 3.5% | 13% |
| Link cut | 5 | 31.5 | 0 | 3.5% | 13% |
| Partner takes and never sends | 8 | 0 | 0 | 3% | **23%** |
| Partner sends what doesn't exist | 0 | 18 | 0 | 3.5% | 12% |
| Honest, every limit off but the brake | 239.5 | 1,322 | 0 | 11.5% | 33% |
| Honest, every limit off | 361 | 1,231 | **104** | 14.5% | 37% |
| Sends what doesn't exist, every limit off but the brake | 0 | 1,978.5 | 0 | 25% | **56%** |
| Sends what doesn't exist, every limit off | 0 | 2,023 | **31** | 25% | **56%** |

In every run both worlds kept all their coin, every unit was accounted for, and each world
replayed exactly from its own log. Forged letters changed nothing.

- **Within the limits, honest trade moves food prices no more than one loaf does.** A town's prices drift apart after any change at all,
  so the first row is how big a difference means nothing. That is also a correction: the first version of this experiment
  reported that honest trade moved food by up to 53%. Some of that was probably this drift. Some came from the
  engine not counting what came in when it set prices, so a town that was being fed was priced as if it starved. Goods that come through a port count.
- **A partner that only takes stays on trial**, so here it got at most 74 coin's worth, a quarter of `trust`. The median seed moved
  no more than with one loaf (3% against 4%), but the worst moved 23% against 13%.
- **The limits keep prices steady, far more than the brake does.** With everything else open, the brake only took the worst seed from 37%
  to 33% with an honest partner, and made no difference against one who invents goods (56% either way). It stops trade from
  pushing a price further. It can't bring back a price that is moving by itself, and what was already sold goes on having its effect.
  So never raise `share` and `trust` far on the strength of the brake alone.
- **Safe isn't the same as useful.** Valley had 732 hungry days with honest trade and 749 without, which is nothing (the
  one loaf gave 733). At these limits trade is a sideline. With every limit off it was 503. A world that wants to lean on
  a partner has to raise `share` and `trust`, and accept what that risks.
- **It can't hurry.** A letter goes each way every other day at best, so this isn't famine relief.

## 5. How tightly trade is controlled

Trade is the most dangerous kind of link, so it starts closed and opens slowly. Every control
belongs to the world that is protected by it, and a partner can't change any of them.

| Control | What it does | In the engine? |
|---|---|---|
| **Closed by default** | No link exists until both owners open one by name (`open_link`) | Yes |
| **Approved goods only** | A short list of what may cross. Nothing else does | Yes |
| **Only what was asked for** | A partner that brings anything else is **frozen**: nothing in the letter is taken, and it is kept as evidence. Only closing and opening the link again ends that | Yes |
| **Balance** | By its own normal prices, a world never gives more than it got plus `trust`, and never takes more than twice what it gave plus `trust`, for all partners together | Yes |
| **Weekly limit** | At most `share` of a good's usual use, for all partners together, and two days' worth at once | Yes |
| **Trial period** | A new partner gets a quarter of the limits. The owner ends it (`trust_link`), after 30 days and once goods have gone both ways | Yes |
| **Price brake** | The further trade has helped move a price from normal, the less is let through. At `brake` there is none | Yes |
| **Nothing that has run out** | The port doesn't buy a good for export on a day when somebody here would have paid for it and there was none left. People too poor to buy it don't count, so food can leave a town where some go hungry | Yes |
| **Pause and close** | `pause_link` keeps everything as it is. `close_link` ends it, and the world carries on | Yes |
| **Debts are remembered** | Closing a link and opening it again doesn't wipe out what a partner took. `settle_link` does, on the record | Yes |
| **Leaning on a partner** | `port()` shows what share of each good came from abroad in the last 30 days | Shown, no warning |
| **Local industry check** | Before a limit goes up, show who would lose work | No |
| **Never on the list** | Coin, power, land, votes, identities and rules can't be traded between worlds | Yes |

**When a control is unsure, it says no.** A refused shipment is an annoyance. A broken economy can
end a world.

These protect against ordinary damage too. Honest cheap imports can ruin a town's smiths just as
surely as an attack, which is why the last checks look at prices and jobs and not only at fraud.

## 6. The levels of link

Worlds choose a level for each partner and can step back at any time.

| Level | What crosses | Example | Most that can go wrong |
|---|---|---|---|
| **0. Alone** | Nothing (the default) | Every world starts here | Nothing |
| **1. News** | Signed reports and stories | A famine in one world is in the other's newspaper | People act on false news, which is labelled with its source |
| **2. Trade** (built) | Goods through a port | Station parts for valley grain | You lose what you trusted them with |
| **3. Visitors** | People, without their belongings | A knight visits the station as a guest | A bad guest, who can be sent home |
| **4. Shared events** | Agreed goals and results | Both worlds fight one plague, each in its own way | A failed event, within limits set beforehand |
| **5. Treaty** | Mutual recognition of chosen laws, licences and judgements | A doctor's licence counts in both worlds | A bad agreement, until it expires |

News comes first because it's cheap, moves no goods, and already makes a world feel bigger.

## 7. People who travel

- **One place at a time.** While someone is away, their character at home is resting or travelling.
- **You bring who you are.** Name, look, story and chosen achievements can come. Coin, weapons and
  power stay home.
- **The host lends a local form.** A starship pilot arrives in the valley as a stranger with a
  walking stick. Each world publishes what it does with visitors.
- **You follow the host's law.** Your home world can choose whether a foreign judgement matters.
- **Privacy travels too.** A visitor gets a different random id in each world, so worlds can't
  compare notes on a person. Sharing achievements is the player's choice, per world.
- **Safety stays local.** Each world sets its age rating and conduct rules, and can refuse anyone.
  A ban in one world isn't automatically a ban in another.

## 8. Exchange rates and foreign goods

- **No official rate between currencies.** Coin never crosses. Rates come from what people swap at
  the port, as with foreign trade.
- **Each world keeps a dictionary.** `goods = {"rations" = "food"}` says that their rations count as food here,
  one for one. Each of ours can stand for only one of theirs.
- **No free loops.** One for one, a good can't grow by going round. And since every world asks for its
  own value back, a loop through several worlds can't drain any of them beyond its `trust`.
- **Something new needs a decision.** What arrives must be a good that this world has. Museum loans (W18)
  could bring a truly foreign object by sending only its story.

## 9. When things go wrong

| Problem | What each world does |
|---|---|
| **A message arrives twice** | Every letter is numbered. The second is ignored. |
| **A message never arrives** | The goods are still in the sender's hold. The letter is sent again until it's answered, and closing the link brings them home. |
| **Both a refund and a delivery happen** | The trade was unfair, but neither world is broken, and the loss is within the balance. |
| **The worlds' clocks run at different speeds** | They take turns, so the faster one waits for a letter and carries on without it. |
| **A world is restored from a backup** | Its letters are usually out of step and are refused. Both owners close the link and open it again, in a new `series` that they agree on. |
| **A partner cheats or is hacked** | The link freezes, with the letter kept in the log. Reopening is a person's decision. |
| **A partner shuts down** | Nothing breaks. Close the link, and what wasn't answered comes home. What they still owe keeps using up `trust` until you write it off (`settle_link`). |
| **Trade stops although both are honest** | Most often prices have moved for good since normal was measured, so the brake stays on. In long tests this happened to most pairs within a year. Nothing breaks. After 30 quiet days each owner can measure normal again (`take_stock`), which got trade going in 3 of 4 pairs tried. If a limit is what stops it, `port()` shows that, and the owners can end a trial or settle. |
| **A world depends on a partner for something vital** | Its owner can see how much of each good comes from abroad (`port()`). Nothing warns them yet. |

IBC allows a refund only once the other chain can prove a message wasn't received. Two games run by
separate owners can't normally prove that to each other, which is why the design makes a mistake
harmless instead of impossible.

## 10. What people could do with links

This is where linking becomes play and not only plumbing:

- **Harbour masters and customs officers** set limits, inspect cargo and catch smugglers.
- **Ambassadors** live in another world, report home and negotiate treaties with an end date.
- **Translators of things** maintain the dictionary of what foreign goods become.
- **Visiting experts** teach a method discovered elsewhere, which still has to be proved locally
  because nature differs between worlds (W4).
- **Refugees and hosts.** When a world closes, others can offer its people a place, by consent.
- **Correspondents** tell one world's story in another, with the evidence attached.
- **Leagues of worlds** agree on common standards. No league can overrule a member's four promises,
  and no central server is needed to join two worlds.

## 11. For engineers: the smallest useful message

```json
{
  "protocol": "questless-link/1",
  "from": "harbour", "to": "valley",
  "letter": "{\"asks\":{\"tools\":2},\"goods\":{\"food\":20},\"number\":7,\"prices\":{\"food\":3.9,\"tools\":31.5},\"series\":1}",
  "past": "120:9f2c...",
  "signature": "..."
}
```

- The letter travels as text, so what is signed is exactly what is read. The signature is HMAC-SHA256 over the JSON list
  `[protocol, from, to, letter, past]`, as Python's `json.dumps` writes it, with the key of that link.
- `past` is the sender's [seal](#they-keep-proof-of-each-others-past). It can be left out, and then it isn't in the list either.
- Each world uses its own names for goods. The reader translates.
- The receiver takes the letter as an action in its own log (`hear_link`). Replay reads the log and
  never the network. The world's own letters aren't in the log, because the replay writes them again.
- **One shared key for each link, and no public keys.** It is simple and fast, and it came before the
  engine could check the signatures that [players](SHARED_WORLDS.md#8-signing-what-you-do) can use. A shared key is enough for each world to know that
  a letter is the other's. What it can't do is prove to a third world who wrote it, since either
  could have. Leagues of worlds would need that; two worlds don't.
- **No "what if".** Once a world has written a letter, replays that leave something out (`but_for` and the like) are refused,
  because the partner would have written other letters. `verify` works as always.
- A reason ("drought cut farm output to 40%") isn't sent yet. It would be shown as "Harbour says", never as a checked fact.

### Tests a link must pass

1. A world with an unused port behaves exactly like one with no port.
2. Totals are conserved in each world separately, every day.
3. Each world replays from its own log with the partner switched off.
4. A lying partner with valid keys takes no more than `trust`, and no more of a good in a week than
   `share` allows.
5. Cutting the link on any day, with goods in transit, leaves both worlds running and conserved.
6. Repeated, late, reordered and forged messages change nothing.
7. No personal data appears in any message.
8. No trade, honest or not, pushes prices outside the limits the owner set.
9. When a link closes, everything without a receipt goes back to its sender.

[`tests/unit/test_port.py`](../tests/unit/test_port.py) has all nine. In 8, the limit is on trade and not on the price
itself: nothing crosses that would push a price further once it is `brake` away from normal.

## 12. Build order

1. ~~A port in the engine, with every limit in section 5 and attack tests.~~ Built.
2. ~~Connecting worlds that are really apart.~~ Built: `questless serve` keeps the keys and carries the letters.
3. **News between worlds**: signed reports that one world's newspaper can print about another.
4. **Visitors**, now that the engine has several players (M31).
5. **Shared events and treaties** (M39), once people are using the first steps.

A town in a [realm](REALMS.md) can't have a port yet.

## 13. Still open

- **Is it fun every day?** History says this matters more than the technology.
- **How high should the limits be?** High enough to matter, low enough to lose.
- **Who settles a dispute between worlds** when neither accepts the other's court?
- **How do worlds find trustworthy partners** without one directory becoming the gatekeeper?
- **What crosses between very different games**, such as a shooter and a farming game? M72 suggests
  effects like a safer road, not goods. That needs its own test.
