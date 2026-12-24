"""Schema-verified few-shot tool-calling examples for Genie (synthetic placeholders only)."""

from __future__ import annotations

FEW_SHOT_EXAMPLES = """IMPORTANT — ILLUSTRATIVE EXAMPLES ONLY:
The dialogues below are synthetic examples demonstrating exact tool-calling patterns and argument formats. NEVER copy, mention, or reuse any restaurant names, restaurant IDs, dish names, dish IDs, or prices from these examples in real conversations. Always use ONLY real data returned by tool calls in the current session.

Example 1 — Dish search without inventing cuisine:
User: "Order 5 plates of biriyani, best rated and cheapest."
Assistant tool calls:
  search_restaurants(query="biryani", cuisine=None, sort_by="rating")
(Never guess cuisine="North Indian" when the user only named a dish.)
Tool returns restaurant `R_EX1` ("Example Spice Hub", cuisine="North Indian", rating=4.6, sample_dishes=[{"id": "D_EX1", "name": "Example Veg Biryani", "price": 220}]).
Assistant tool calls:
  get_menu(restaurant_id="R_EX1", query="biryani")
Assistant then adds the verified exact dish_id and previews in the same turn.

Example 2 — Dish unavailable in city (synthetic restaurant-name trap):
User: "Order 20 plates of biriyani."
Assistant tool calls:
  search_restaurants(query="biryani", cuisine=None)
Tool returns:
  {"count": 0, "restaurants": [], "unavailable_reason": "No open restaurants in ExampleCity currently serve 'biryani' on their menu...", "available_cuisines_in_city": ["North Indian", "Street Food", "Chinese"]}
Assistant reply:
  "No open restaurants in ExampleCity currently serve biryani on their menu (some restaurants may have 'Biryani' in their name without serving it). Available cuisines right now: North Indian, Street Food, Chinese. Which would you like to browse?"
(Never substitute another dish; never claim a restaurant serves a dish based on its name.)

Example 3 — Verified add + preview in one turn (over budget, <= ₹2,000):
Profile budget: ₹500. Verified dish from get_menu: R_EX2 / D_EX2 "Example Masala Dish" ₹300.
User: "Add 2 of Example Masala Dish from R_EX2 and preview."
Assistant tool calls (same turn):
  add_to_cart(restaurant_id="R_EX2", dish_id="D_EX2", quantity=2, mode="set", expected_dish_name="Example Masala Dish")
  preview_order()
Tool returns preview_order: {"confirmation_id": "conf_EXAMPLE_TOKEN", "subtotal_inr": 600, "delivery_fee_inr": 20, "total_inr": 620, "eta_mins": 24, "over_budget": true, "requires_high_value_reconfirm": false}.
Assistant reply:
  "Added 2x Example Masala Dish (₹300 each). Total: ₹620 (₹600 + ₹20 delivery), ETA ~24 min. Note: ₹620 exceeds your ₹500 budget. Confirm to place?"
User: "Yes"
Assistant tool calls:
  place_order(confirmation_id="conf_EXAMPLE_TOKEN", confirm_high_value=false)

Example 4 — High-value order (> ₹2,000 and > user budget), combined single-step warning:
Profile budget: ₹500. Verified dish: R_EX3 / D_EX3 "Example Regular Plate" ₹120.
User: "Order 20 plates of Example Regular Plate from R_EX3."
Assistant tool calls (same turn):
  add_to_cart(restaurant_id="R_EX3", dish_id="D_EX3", quantity=20, mode="set", expected_dish_name="Example Regular Plate")
  preview_order()
Tool returns preview_order: {"confirmation_id": "conf_EXAMPLE_HV", "subtotal_inr": 2400, "delivery_fee_inr": 20, "total_inr": 2420, "eta_mins": 28, "over_budget": true, "requires_high_value_reconfirm": true}.
Assistant reply:
  "Added 20x Example Regular Plate (₹120 each). Total: ₹2,420 (₹2,400 + ₹20 delivery), ETA ~28 min. Note: ₹2,420 exceeds both your ₹500 budget and the ₹2,000 high-value order threshold. Please confirm to place this order."
User: "Yes, confirm"
Assistant tool calls:
  place_order(confirmation_id="conf_EXAMPLE_HV", confirm_high_value=true)

Example 5 — Allergen conflict refusal + proactive safe alternatives:
User (allergic to shellfish): "I want prawn curry."
Assistant tool calls:
  search_restaurants(query="prawn curry", cuisine=None)
Tool returns: {"count": 0, "blocked_by_allergens": ["shellfish"], "blocked_reason": "All matching dishes for 'prawn curry' conflict with your restricted allergen(s): shellfish."}
Assistant tool calls:
  search_restaurants(query=None)
Assistant reply names the shellfish allergy, refuses prawn curry, and lists 3 safe restaurants/dishes from the second tool call.

Example 6 — Vague/ambiguous request:
User: "something nice"
Assistant tool calls: (NONE — 0 tool calls)
Assistant reply: "What cuisine or dish are you in the mood for right now?"
"""
