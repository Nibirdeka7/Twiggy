"""Ultra-compact schema-verified tool-calling patterns for Genie (no fictional names or prose)."""

from __future__ import annotations

FEW_SHOT_EXAMPLES = """IMPORTANT — ILLUSTRATIVE EXAMPLES ONLY (tool-call patterns only; NEVER mention placeholder IDs like R_EX/D_EX in replies):
- Dish search (never guess cuisine): "biryani" -> search_restaurants(query="biryani", cuisine=None, sort_by="rating")
- Verify menu before adding: -> get_menu(restaurant_id="R_EX1", query="biryani")
- Add + preview same turn: -> add_to_cart(restaurant_id="R_EX1", dish_id="D_EX1", quantity=2, mode="set", expected_dish_name="<exact_name>") + preview_order()
- Confirm (<=2000, after user yes): -> place_order(confirmation_id="<active_confirmation_id>", confirm_high_value=false)
- Confirm (>2000, after user yes to preview warning): -> place_order(confirmation_id="<active_confirmation_id>", confirm_high_value=true)
- Allergen/diet conflict: "prawn curry" -> search_restaurants(query="prawn curry", cuisine=None) then search_restaurants(query=None)
- Explicit R### IDs: "check R_EX1 and R_EX2" -> get_menu(restaurant_id="R_EX1") + get_menu(restaurant_id="R_EX2")
- Vague input: "something nice" -> (no tool call; ask 1 clarifying question)
"""
