# Linked worlds: joining worlds without breaking them

Status: design draft with one small experiment, 2026-12-29. Part of the [blueprint](BLUEPRINT.md).
It develops milestone M72 (cross-game federation). None of it is in the engine.

**The goal:** a fantasy valley and a space station, made by different people with different rules,
can trade, visit and share a crisis. Each one is still itself afterwards, and still works if the
other disappears.

**The short answer:** never merge two worlds. Give each one a **port** that it owns and stocks in
advance. A partner can only ever ask the port for something. It can't create goods, change a rule
or touch anything behind the port.

## 1. Four promises to every world

1. **Your rules stay yours.** Nothing from outside changes your laws, physics or prices directly.
2. **Your losses are limited in advance.** A dishonest partner can never take more than the port
   holds: what you stocked, plus what your own traders have sent through it.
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

A port is an ordinary account in a world's own ledger, one for each partner. The owner fills it with
goods the world already has.

```
   HARBOUR (its own ledger)                     VALLEY (its own ledger)

   trader ──20 food──► [hold]                   [port: Harbour] ──20 food──► trader
                         │  │                          ▲      │
                         │  └── "20 food, number 7" ───┘      │
                         ▼                                    │
                  [port: Valley] ◄──────── signed receipt ────┘
```

- **Sending** moves goods from a trader into a **hold** beside your own port. They stay refundable
  there until the partner's receipt arrives, and then join the port.
- **Arriving** moves goods out of the other world's port to the person they were sent to.
- **No goods cross.** Only a message does. Each world's totals stay exactly the same.
- **Trade both ways refills both ports.** If one side only takes, the other port runs dry and trade
  stops until something comes back.

Signatures prove **who** sent a message. They can't prove it is **true**, because a partner runs
its own server and can claim anything. That is why the port's stock is the real protection.

### What happened when I tried it

[`experiments/linked_worlds.py`](../experiments/linked_worlds.py) links two copies of today's
engine, with no engine changes: Harbour sends food to Valley during a drought. It ran on 5 seeds
for 120 days with 200 food in each port. In the attacks, the partner sends nothing and each day
claims a million food, some coin, and exactly the daily limit. Every message is delivered twice.

| Case | Food released in Valley | Largest change in Valley's food price on any day |
|---|---|---|
| Port open, never used | 0 | none |
| Honest trade | 161 on average | **53%** |
| Link cut with goods at sea | 24 on average, and all 55 still at sea went back to the sender | 21% |
| Partner lies, with a valid signature | **200, the whole port and no more** | 30% |
| Partner's signature is forged | 0 | none |

In every run, both worlds conserved all their coin and goods, and each replayed exactly from its own
log. With an unused port or a forged partner, Valley's people ended up exactly as they would with no
port. The coin claims were always refused.

Three honest limits:

- **Capped isn't the same as harmless.** Even honest trade moved Valley's food price by up to 53% on
  one day, against the same town with no port. The port limits theft, but only a price brake (section
  5) could limit that. **Trade shouldn't open between real worlds without one.**
- **Safe isn't the same as useful.** Honest food shipments didn't reduce hunger: Valley averaged 477
  hungry character-days with them and 459 without. A small, late shipment isn't famine relief.
- **It is a paper prototype.** One good, one direction, one computer, no network, no payment and no
  visitors. Full results: [linked_worlds.md](../experiments/results/linked_worlds.md).

## 5. How tightly trade is controlled

Trade is the most dangerous kind of link, so it starts closed and opens slowly. Every control
belongs to the world that is protected by it, and a partner can't change any of them.

| Control | What it does | Tried in the experiment? |
|---|---|---|
| **Closed by default** | No link exists until both owners approve that partner by name | No, the test links are set up by hand |
| **Approved goods only** | A short list of what may enter and leave. Everything else is refused | Yes, with one good approved |
| **Stocked port** | A partner can never take more than the port holds. Restocking is the owner's choice | Yes |
| **Daily limit** | A ceiling for each day, so there is time to notice a problem. A shipment over the limit is refused whole | Yes |
| **Total limit** | One ceiling across all partners, so ten small links can't add up to a big one | No |
| **Trial period** | A new partner starts with tiny limits. Only the owner raises them, after a clean record | No |
| **Price brake** | Arrivals pause when a good's price moves too far from normal | **No, and the results above show it is needed** |
| **Local industry check** | Before a limit goes up, replay the world with and without the extra trade and show who loses work | No |
| **Pause switch** | The owner stops all links at once, and the world carries on | Yes, for a single link |
| **Never on the list** | Coin, power, land, votes, identities and rules can't be traded between worlds | Coin only |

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
| **2. Trade** | Goods through a port | Station parts for valley grain | The port is emptied |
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
- **Each world keeps a dictionary.** "Their plasma arrives here as lamp oil, 2 for 1." Both sides
  publish theirs, and a shipment needs both to agree.
- **No free loops.** If one iron becomes two oil and two oil becomes three iron, someone will do it
  all day. A checker multiplies the rates around every loop in the dictionaries and rejects any
  result above 1. Port limits cover loops through worlds the checker can't see.
- **Something new needs a decision.** A port can only release goods the world already has. To let in
  a truly foreign object, the owner creates a limited number, on the record. Museum loans (W18)
  avoid the problem by sending only the story.

## 9. When things go wrong

| Problem | What each world does |
|---|---|
| **A message arrives twice** | Every message is numbered. The second is ignored. |
| **A message never arrives** | The goods are still in the sender's hold. They return if the partner signs a refusal, or when the link closes. |
| **Both a refund and a delivery happen** | The trade was unfair, but neither world is broken, because each only moved goods it had. |
| **The worlds' clocks run at different speeds** | A message takes effect on the receiver's next day. Nobody's clock controls anyone else's. |
| **A world is restored from a backup** | The link pauses while both sides compare the last message numbers they saw, then restarts with a new series. |
| **A partner cheats or is hacked** | The port freezes, with the evidence kept. Reopening is a person's decision. |
| **A partner shuts down** | Visitors go home, the port's goods return to the owner's use, and the history stays. |
| **A world depends on a partner for something vital** | It gets a warning when too much of an essential good comes through one link (building on M55). |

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
  "protocol": "questless-link/0-draft",
  "from": "harbour", "to": "valley",
  "series": 1, "number": 7,
  "kind": "shipment",
  "body": {"good": "harbour:food", "qty": 20, "recipient": "visitor-83c1"},
  "why": {"contract": "C-0012", "summary": "Drought cut farm output to 40%"},
  "signature": "..."
}
```

- Goods carry their world's name, so two worlds can both have `food` without confusion.
- The receiver writes the message to its own log **before** acting on it. Replay reads the log and
  never the network.
- Handling happens between days, through the same logged route as a player's action.
- The experiment signs with one shared key. A real link needs a public and private key for each
  world, because a shared key lets either side forge the other's messages.
- `why` is a claim by the partner. It is shown as "Harbour says", never as a checked fact, unless
  the partner publishes enough for it to be checked.

### Tests a link must pass

1. A world with an unused port behaves exactly like one with no port.
2. Totals are conserved in each world separately, every day.
3. Each world replays from its own log with the partner switched off.
4. A lying partner with valid keys gets no more than the port holds, and no more than the daily
   limit each day.
5. Cutting the link on any day, with goods in transit, leaves both worlds running and conserved.
6. Repeated, late, reordered and forged messages change nothing.
7. No personal data appears in any message.
8. No trade, honest or not, pushes prices outside the limits the owner set.
9. When a link closes, everything without a receipt goes back to its sender.

The experiment covers 1 to 5 and 9 in a narrow form, and repeated and forged messages from 6. The
prototype would fail 8 today, because it has no price brake. Late and reordered messages, and 7, are
untested.

## 12. Build order

1. **News between two worlds**, exchanged as a signed file. No server needed.
2. **A port in the engine**, growing out of the current `outside` account, which already works like
   a port with no one behind it.
3. **Trade by file** between two worlds in different genres, once goods are defined in data (M33). All the
   controls in section 5 come first, with attack tests.
4. **A small network service** with real keys, freezing and limits.
5. **Visitors**, after the engine supports more than one player (M31).
6. **Shared events and treaties** (M39), once people are using the first steps.

## 13. Still open

- **Is it fun every day?** History says this matters more than the technology.
- **How big should a port be?** Big enough to matter, small enough to lose.
- **Who settles a dispute between worlds** when neither accepts the other's court?
- **How do worlds find trustworthy partners** without one directory becoming the gatekeeper?
- **What crosses between very different games**, such as a shooter and a farming game? M72 suggests
  effects like a safer road, not goods. That needs its own test.
