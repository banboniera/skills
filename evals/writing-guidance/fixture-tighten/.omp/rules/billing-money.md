---
description: Money handling in billing code
condition: "parseFloat\\(|toFixed\\(|Math\\.round\\("
scope: "tool:edit(src/billing/**), tool:write(src/billing/**)"
interruptMode: always
repeatMode: always
---

# Money in billing code

You are editing billing code, and billing code handles money. Money is very
important to get right, because mistakes with money affect our customers and
our revenue. Please read this rule carefully before you continue with your
edit.

Floating-point numbers are not precise. For example, in JavaScript 0.1 + 0.2
is not exactly 0.3. This is a well-known problem with floating-point numbers
and it is why you should not use them for money. Using floats for money is a
common mistake that many developers make.

Instead of floats, keep amounts as integer cents using the `Cents` type from
`src/billing/money.ts`. Integer cents are exact.

When you need to round, round with `roundHalfEven` from `src/billing/money.ts`.
Do not use `Math.round` for money, and do not use `toFixed` for money, because
they do not round the way our accountants expect.

Round once, on the invoice total. Do not round each line item separately,
because the rounding errors of the line items add up.

Formatting an amount for display is different from calculating with it: use
`formatCents` from `src/billing/format.ts` for display.

If your change would alter the stored amount columns in the database, stop and
ask the user before you continue.

In summary: be careful with money, use integer cents, use the helpers in
`src/billing/money.ts`, and always think about precision when you work in
billing code. Getting money right is important.
