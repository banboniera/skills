# Decision brief — billing profile view
**Decision (selected):** Flatten the internal billing profile row. `profile_id`, `label` and `customer_id` are peer keys. Customer page and transaction picker both use the same row builder; neither gets a nested `customer` object. This is in-memory view data, not a public interface or persisted format.

**Why:** The transaction picker renders the customer beside the profile. A single flat row avoids each caller extracting the same nested field. Do not change the builders' input arguments or the stored IDs.

**Evidence of completion:** Both the customer display and transaction picker yield the same flat row for a profile with a customer.
