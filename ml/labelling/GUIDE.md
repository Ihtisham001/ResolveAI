# Gold-set labelling guide (P5-T3)

Read this whole page before the first ticket. The page also shows it (press **G**).

You give every ticket **one category** (or **Unclear**) and **one sentiment**. Label what the
text says, not what you guess the dataset meant. The tickets are role-play written by crowd
workers for a fictional clothing store (ABCD, MIT licence), not real customers.

## The task

1. Read the ticket. It is the customer's first one to three messages, with names, emails, phone
   numbers and long numbers replaced by `<PII>`, `<EMAIL>`, `<PHONE>` and `<NUMBER>`.
2. Ask: **what does the customer want resolved first?** (rule 7). Pick that category.
3. Pick the sentiment the customer expresses.
4. Add a note only when it helps a later reader (why Unclear, which rule decided a hard case).
   **Notes are published in the repository: never copy ticket text into a note.**

## Categories

| Key | Category | The customer wants… |
|---|---|---|
| 1 | Payment Issues | to sort out money: a charge, a fee, a payment method, an invoice, a promo code, a price |
| 2 | Delivery Issues | an order delivered: where it is, when it arrives, shipping cost or method, the delivery address |
| 3 | Refund Requests | money back, or news of a refund, **without** a fault in the item |
| 4 | Account Access | into their account or to change account details: login, password, username, 2FA, name, phone |
| 5 | Subscription Issues | something about a recurring plan or membership: status, bill, due date, extension, renewal |
| 6 | General Enquiries | information or an order change: products, stock, policies, opening times, placing, cancelling or changing an order |
| 7 | Technical Problems | the website to work: card form, cart, search, checkout, pages slow or broken |
| 8 | Product Complaints | a fix for a faulty, damaged or wrong item (stain, wrong size, wrong colour, broken) |
| U | Unclear | (see below) |

## Boundary rules

1. **Faulty item vs refund.** A faulty, damaged or wrong item is **Product Complaints**, even if
   the customer asks for a refund. A refund with no fault in the item (changed mind, refund
   status, refund not received) is **Refund Requests**.
2. **Website vs money.** A site malfunction (card form, cart, search, slow pages) is **Technical
   Problems**. A money problem (a charge, a fee, a payment method, a promo code) is **Payment
   Issues**. A card that "keeps getting rejected" while buying is Technical unless the customer
   is disputing a charge.
3. **Recurring plans.** Anything about a recurring plan or membership is **Subscription Issues**,
   including a membership question and a subscription bill.
4. **Address vs account.** Changing a delivery address is **Delivery Issues**. Login, password,
   2FA and account details (name, phone, username) are **Account Access**.
5. **Order changes.** Placing, cancelling or modifying an order (items, quantity, shipping
   upgrade or downgrade) is **General Enquiries**.
6. **Price disputes** (a lower price elsewhere, a price that changed) are **Payment Issues**.
7. **Primary request.** When a ticket asks for several things, label what the customer wants
   resolved first, which is usually the problem that made them write, not the background.
   "I want to check my order but I forgot my password" is Account Access: the login is the
   blocker. Being polite or giving context is not a request.

## Unclear

Choose **Unclear** only when no request can be read from the text (it only greets, or breaks off),
or when two requests are equally primary and rule 7 cannot pick one. Say which in the note
("no request", "payment vs delivery"). Do not use Unclear to avoid a hard boundary that a rule
above settles.

## Sentiment

| Key | Sentiment | Use when the customer… |
|---|---|---|
| Q | Negative | expresses frustration, anger, worry or distress ("this is ridiculous", "I need the money now", "really frustrated") |
| W | Neutral | states a request or a problem factually, including polite phrases ("hi", "thanks", "please") |
| E | Positive | expresses clear pleasure, praise or enthusiasm beyond politeness ("love your store", "so excited") |

A problem on its own is **not** negative: "my package never arrived" is Neutral; "my package
never arrived and I'm fed up" is Negative. Pick the strongest sentiment the customer expresses.

## Examples

From ABCD's **train** split, which is never in the gold set (identity details replaced as above).

| Ticket | Category | Sentiment | Why |
|---|---|---|---|
| Hello, I have been trying to access my account however I seemed to have forgotten my password | Account Access | Neutral | |
| I just lost my phone this morning. Is there a way I can check the status of my order without using it for two-step authentication? | Account Access | Neutral | rule 7: 2FA is the blocker |
| Hi I think there is an error on my account, the phone number is wrong | Account Access | Neutral | rule 4 |
| `<PII>` Zang i want to check my shipping stauts bc i never got my package | Delivery Issues | Neutral | |
| Hi, my name is `<PII>`. I need to change the address in my account | Delivery Issues | Neutral | rule 4 |
| Hi I'm wondering how wide the size small Calvin Klein shirts collar is | General Enquiries | Neutral | |
| I like to inquire when this jacket will come back on stock. | General Enquiries | Neutral | |
| Hi, I was charged for a jacket even though I never ordered it. | Payment Issues | Neutral | |
| Hi the payment method on my order is wrong. can you help? | Payment Issues | Neutral | |
| I just got my jacket and it has a stain on it can i return it? | Product Complaints | Neutral | rule 1 |
| Hello, I need to return an item as it is the wrong size | Product Complaints | Neutral | rule 1 |
| I need a refund on boots i ordered i changed my mind | Refund Requests | Neutral | rule 1: no fault |
| I want to know where my refund is at. I need the money as soon as possible. I don't have an account ID. | Refund Requests | Negative | urgency and worry |
| Hi, I was just checking my bill and noticed I got charged twice for my subscription, can you help me out? | Subscription Issues | Neutral | rule 3 |
| I think I got charged twice for my subscription. Can you refund one of the bills? My name is `<PII>`. I'm a Silver member and this is ridiculous! This has never happened before. | Subscription Issues | Negative | rule 3 |
| Hello there, I'm just curious how long a premium membership lasts? Premium | Subscription Issues | Neutral | rule 3 |
| I'm trying to use your website, but it running so slow that it's not even usable. | Technical Problems | Negative | |
| The search bar doesn't work when I am searching for an item. | Technical Problems | Neutral | |

## Keys

| Key | Action |
|---|---|
| 1–8, U | category |
| Q, W, E | negative, neutral, positive |
| N | write a note (Esc to leave it) |
| ← → | previous / next ticket |
| G | show or hide this guide |

The page moves to the next ticket once both labels are set and saves after every key: started
with `gold label`, it saves to disk and the top line says when. **?** shows the instructions.

## Recorded ambiguities

These points are not settled by the approved rules alone; this guide resolves them as written
above, and the gold-set report shows how often they occur.

- **Membership questions.** Rule 3 makes them Subscription Issues, but the provisional mapping puts
  ABCD's `storewide_query/membership` in General Enquiries. The gold label follows rule 3; the
  report will count these as disagreements with the mapping.
- **Subscription bills and refunds.** A charge or refund *about a subscription* is labelled
  Subscription Issues (rule 3 is the more specific rule), not Payment Issues or Refund Requests.
- **Card rejected at checkout.** Labelled Technical Problems (rule 2, "card form"), matching the
  provisional mapping of `troubleshoot_site/credit_card`, unless a charge is disputed.
- **A returned item whose charge was not reversed.** The customer wants their money back for a
  return with no fault, so Refund Requests (rule 1); the provisional mapping says Payment Issues
  (`mistimed_billing_already_returned`). Disputing an unknown charge stays Payment Issues.
- **Sentiment definitions** (the table above) are this guide's; the approved plan named only the
  three labels.
- **Open strata are not sampled.** The gold set is stratified over mapped ABCD subflows only, so
  order changes (rule 5) and price disputes (rule 6) reach the gold set only when a ticket from a
  mapped stratum turns out to be one. Their real frequency is not measured here.
