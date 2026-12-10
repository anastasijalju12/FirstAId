# User guide

FirstAId keeps the stock of medicines and medical equipment and helps you order early. There are two kinds of users:

- **Administrators** see every location and do the planning: suppliers and prices, forecasts, recommendations, purchase orders, order request approval and users.
- **Local users** work for one location, such as a ward. They see that location's stock and alerts, record what was used and received, and ask the administrators for orders.

Everyone signs in with an email and password; administrators create the accounts. In the demo the users are:

- `admin@firstaid.example`;
- the local users `emergency.department@firstaid.example` and `surgery.ward@firstaid.example`.

Their passwords are in `.env`; see the [README](../README.md#quick-start).

Common to every page:

- **Bell.** The bell next to the app name shows unread notifications. Click one to go to what it is about, or use **Mark all as read**.
- **SIMULATED badge.** A result with this badge was made by the mock ML fallback, not by the real model. In a normal start there are none.
- **"Changed by someone else" (409).** Someone saved a change to the same item after you opened it. Reload and do it again; nothing was overwritten.

## Administrators

The menu: Dashboard, Inventory, Resources, Forecasts, Planning policies, Alerts & Recommendations, Order requests, Suppliers & Procurement, Users.

### Dashboard

- **Needs attention** is at the top: a one-line summary that expands to the full list. It lists the open alerts and the recommendations waiting for a decision, with their actions in place: acknowledge or resolve an alert, accept or reject a recommendation. It also counts the order requests waiting for approval.
- **Totals:** active resources, total stock, stock value, open alerts, and suggestions to review.
- **Shortage risk:** resources whose usable stock is low, with the reason.
- **Expiring soon:** batches that expire within the warning window (30 days by default).
- **Consumption forecasts:** the latest 7, 14 and 30-day forecasts per resource and location, with the model that made them.
- **Latest stock movements.**

The badge on **Alerts & Recommendations** counts open alerts plus undecided recommendations.

### Inventory

Tabs:

- **Current stock:** totals per resource (total, usable, number of locations and batches, next expiry). Open a row to see each batch. Switch between Medicines and Medical equipment.
- **Expiry:** batches by expiry date, expired ones included.
- **History:** every stock movement, filterable by date, resource and location. It shows type, batch, quantity, reference, note and who did it. Nothing is ever deleted from it.

Actions:

- **Record receipt:** stock that arrived without an expected delivery. Medicines need a batch number and expiry date. Supplier, unit cost and delivery note number are optional. Deliveries that were ordered are received under Procurement instead.
- **Record consumption:** what was used, on which date. By default it is taken from the batch that expires first. "↓ Use first" marks that batch (first expiry, first out). You may choose another batch.
- **Transfer:** move stock from one location to another. If the transfer carries out an accepted transfer recommendation, that recommendation is completed.
- **Adjustment:** correct the counted quantity up or down, with a reason (for example after a stock count). Stock never goes below zero.
- **Write off expired stock.** On the Expiry tab, use **Write off all expired…**, or **Write off** on one expired batch or on an "expired" alert. The app first lists the batches and quantities, then sets their stock to 0 in one step.
  - Each write-off is recorded as an adjustment noted "Expired write-off", never as consumption, so forecasts are not affected.
  - Reserved stock is kept and shown.
  - The expiry alerts then resolve.

### Resources

The catalog of medicines and medical equipment.

- **New resource / Edit:** name, code and unit, plus details per category:
  - medicines: active ingredient, strength, form, ATC code;
  - equipment: manufacturer, model, capacity.
- **Deactivate:** the resource leaves lists, pickers and planning but stays in the history. **Activate** brings it back.
- **Filters:** category, and active or inactive.

### Suppliers & Procurement

Tabs:

- **Purchase orders:** **New purchase order** with one or more items (resource, quantity, unit price, destination, expected date). Each item gets an expected delivery. The status follows the deliveries: ordered, partly received, received.
- **Expected deliveries:** filtered by status (open, pending, in transit, delayed, received, cancelled).
  - **Receive** a delivery: the quantity received (it can be less than ordered), and for medicines the batch number and expiry date. Stock increases only now.
  - **Change status:** in transit, delayed or cancelled. A delayed or overdue delivery raises an alert.
  - **New expected delivery:** add one without a purchase order.
- **Suppliers and offers:** entered by hand.
  - **New supplier:** name, tax ID, contact details.
  - **New offer:** a supplier's price, lead time, minimum order and, optionally, available quantity for a resource.
  - **Removing** a supplier or an offer hides it from lists, pickers and planning, but keeps it in the history. A removed supplier can be restored. A removed offer is replaced by entering a new one.

### Planning policies

How the ML service plans each resource.

- **Resource defaults:** one row per medicine.
- **Effective policy per location:** a location can override the default.

| Field | Meaning |
|---|---|
| Criticality | How bad a shortage would be; higher criticality means a higher service level and more safety stock. |
| Minimum required stock | The institution's floor; the safety stock is never below it. |
| Coverage (days) | How many days an order should cover after it arrives (1–30). |
| Planning lead time (days) | How long an order takes to arrive (1–30). |
| Lead time comes from | Set by the institution, estimated from past deliveries, or temporarily the shortest supplier offer (optimistic; a warning says so). |

A pair is planned only when all four values are set, either directly or inherited. Otherwise it gets a forecast but no recommendation, and the page lists what is missing. Saving or removing a policy recalculates the affected recommendations in the background.

The demo policies carry a **synthetic** badge; saving one marks it as set by you. Reusable equipment is not planned; order it by hand.

### Forecasts

1. Choose a resource and a location (or all locations).
2. **Generate forecast** asks the ML service, using up to 365 days of history until yesterday. **Chart history** only changes how much history the chart shows.
3. Read the result:
   - a chart of past consumption and the forecast;
   - totals for the next 7, 14 and 30 days with their ranges;
   - the safety stock and reorder point;
   - any warnings.
4. **Get recommendations** runs the planner for that resource and location and shows the plan it proposes.

The warnings mean the following:

- "limited_data: only N backtest errors" means there is too little history, so the policy's minimum is used as the safety stock.
- "limited_data: 15 calibration samples…" is a standing caveat of the model, not an error.

### Alerts & Recommendations

**Alerts tab.** Each alert has a severity (critical, high, medium, low) and a source:

- **Rule alerts:** expired or expiring batches, delayed deliveries, low stock. They resolve themselves when the condition ends.
- **ML alerts:** predicted shortages from the planner.

Filter by status, severity, type and location. On an alert you can do the following:

- **Acknowledge:** you have seen it. **Unacknowledge** reopens it.
- **Resolve:** close it.
- **Write off** on an expired-batch alert.
- **Suggested action:** an open recommendation for the same resource and location, which you can accept right there.

**Re-check alerts now** re-evaluates the time-based rules at once, for example a batch that entered the expiry window today.

**Recommendations tab.** PURCHASE and TRANSFER proposals with quantity, order-by date and reason. A proposal also shows two risk estimates over the planning horizon:

- **Without the plan:** whether stock would run out, drop below the safety stock or expire unused.
- **With the plan:** the same, if every action is carried out.

Actions on a proposal:

- **Accept a purchase.** Choose the supplier from the current offers, sorted with the cheapest that fit the quantity first, with price, lead time and total. The planner does not choose a supplier. Optionally set the expected date (default: today plus the supplier's lead time). This creates the purchase order and expected delivery. The proposal is completed when the delivery is received.
- **Accept a transfer.** Then **Execute transfer** moves the stock. The proposal is completed when the stock moves.
- **Modify:** change quantity, source, destination or order-by date, with an optional reason. A modified proposal is kept even when a newer run arrives; you accept it later.
- **Reject:** with an optional reason. Rejecting one action of a plan flags the plan's other actions for review. Rejecting a transfer recalculates the plan without that source.

**Refresh all recommendations** makes forecasts and recommendations for every planned resource and location in one run. It shows the progress and the result of the last run. The same run happens automatically every morning at 06:00, or when the app starts if it was off at 06:00. A newer run replaces older undecided proposals.

### Order requests

Requests from local users. The tabs are Waiting for approval, Approved, Rejected and Cancelled.

- **Approve:** choose a supplier with a current offer. Optionally set the expected date and a note to the requester. This creates the purchase order and the expected delivery in one step. A request can be approved only once, even if two administrators click at the same time.
- **Reject:** a reason is required; the requester sees it.

The requester is notified either way.

### Users

- **New user:** full name, email, role and initial password. A local user also needs a location.
- **Set a new password** for a user. This signs them out everywhere; so does changing their role, location or status.
- **Deactivate:** the user can no longer sign in, and their history stays. **Activate** brings them back.

The list also shows each user's last sign-in.

## Local users

The menu: Dashboard, Inventory, Alerts, Order requests, Deliveries, Catalog. Everything is limited to your location; other locations are not shown.

- **Dashboard:** your location's open alerts (acknowledge them here), batches expiring soon, expected deliveries and recent stock changes.
- **Inventory:**
  - **Record consumption:** what was used and when. The batch that expires first is used unless you choose one.
  - **Adjustment:** correct a count, with a reason.
  - **Write off** expired stock at your location.
  - The tabs show current stock, expiry and history, as for administrators.
- **Alerts:**
  - **Acknowledge** an alert to say you have seen it.
  - **Request order…** on an alert opens an order request already filled in for that resource. If a request for that resource is already waiting, a link to it is shown instead.
- **Order requests:**
  - **Request order…:** choose a resource and quantity, optionally a date it is needed by and a note.
  - You can **cancel** a request while it is waiting.
  - You are notified when an administrator approves or rejects it, with their note or reason.
- **Deliveries:** what is on its way to your location. **Receive** a delivery when it arrives: the quantity received, and for medicines the batch number and expiry date. The stock increases then.
- **Catalog:** the list of resources (read only).

Local users do not see prices, suppliers, forecasts, recommendations, planning or other locations. Transfers and purchase orders are made by administrators.
