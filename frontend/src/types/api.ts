export type DietType = "veg" | "jain" | "eggetarian" | "nonveg";

export interface UserContext {
  user_id: string;
  email: string;
  name: string;
  city: string;
  address: string;
  lat: number;
  lng: number;
  diet: DietType;
  allergens: string[];
  default_budget: number;
  is_eval_user: boolean;
}

export interface AuthResponse {
  token: string;
  user: UserContext;
}

export interface EvalTokenResponse {
  token: string;
  user_id: string;
}

export interface SignupPayload {
  name: string;
  email: string;
  password: string;
  city: string;
  address: string;
  diet: DietType;
  allergens: string[];
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface ProfilePatchPayload {
  city?: string;
  address?: string;
  diet?: DietType;
  allergens?: string[];
  default_budget?: number;
}

export interface CartItemOut {
  item_id: string;
  dish_id: string;
  dish_name: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  unit_price_inr: number;
  quantity: number;
  line_total_inr: number;
  prep_minutes: number;
  added_by_name?: string | null;
}

export interface CartOut {
  is_empty: boolean;
  cart_id?: string | null;
  restaurant_id: string | null;
  restaurant_name: string | null;
  items: CartItemOut[];
  subtotal_inr: number;
  delivery_fee_inr: number;
  total_inr: number;
  user_budget_inr: number;
  over_budget: boolean;
  requires_high_value_reconfirm?: boolean;
  high_value_warning?: string | null;
  eta_mins: number | null;
}

export interface AddCartItemPayload {
  restaurant_id: string;
  dish_id: string;
  quantity?: number;
  mode?: "increment" | "set";
  clear_other_restaurant?: boolean;
}

export interface OrderItemOut {
  dish_id: string;
  dish_name: string;
  unit_price_inr: number;
  quantity: number;
  line_total_inr: number;
  added_by_name?: string | null;
}

export interface OrderEventOut {
  status: string;
  note: string;
  timestamp: string;
}

export interface OrderOut {
  order_id: string;
  status: string;
  restaurant_id: string;
  restaurant_name: string;
  items: OrderItemOut[];
  subtotal_inr: number;
  delivery_fee_inr: number;
  total_inr: number;
  eta_mins: number;
  delivery_address: string;
  placed_at: string;
  updated_at: string;
}

export interface OrderListOut {
  items: OrderOut[];
  total: number;
}

export interface TrackOrderOut extends OrderOut {
  remaining_eta_mins: number;
  timeline: OrderEventOut[];
}

export interface OrderPreviewOut {
  confirmation_id: string;
  expires_at: string;
  cart_hash: string;
  restaurant_id: string;
  restaurant_name: string;
  items: CartItemOut[];
  subtotal_inr: number;
  delivery_fee_inr: number;
  total_inr: number;
  eta_mins: number;
  user_budget_inr: number;
  over_budget: boolean;
  delivery_address: string;
  requires_high_value_reconfirm: boolean;
  warning: string | null;
}

export interface CancelOrderOut {
  order_id: string;
  status: string;
  restaurant_name: string;
  cancelled_at: string;
  note: string;
}

export interface ToolCallTrace {
  name: string;
  args: Record<string, unknown>;
  status: string;
  kind?: "tool" | "guardrail" | "internal_retry";
  internal?: boolean;
  latency_ms: number;
  injections_sanitized?: number;
  error?: string | null;
}

export interface UsageMeta {
  input_tokens?: number;
  output_tokens?: number;
  est_cost_usd?: number;
  injections_sanitized?: number;
}

export interface OrderStatusMeta {
  order_id: string;
  status: string;
  remaining_eta_mins?: number;
}

export type PreviewCardStatus = "active" | "submitting" | "placed" | "outdated";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "status";
  content: string;
  tool_calls?: ToolCallTrace[];
  active_tools?: string[];
  preview?: OrderPreviewOut | null;
  usage?: UsageMeta | null;
  status_meta?: OrderStatusMeta;
  isStreaming?: boolean;
}

export interface RecommendationContext {
  city: string;
  temp_c: number | null;
  condition: string;
  emoji?: string;
  meal_slot: string;
  badge_text: string;
  suggestion_prompt: string;
  is_fallback?: boolean;
}

export interface GroupParticipantOut {
  id: string;
  display_name: string;
  diet: DietType | string;
  allergens: string[];
  joined_at: string;
}

export interface GroupSampleDish {
  id: string;
  name: string;
  price: number;
  spice_level: number;
  jain_friendly: boolean;
}

export interface GroupRestaurantSummaryOut {
  id: string;
  name: string;
  cuisine: string;
  rating: number;
  eta_mins: number;
  matching_safe_dishes_count: number;
  min_safe_dish_price: number | null;
  sample_dishes: GroupSampleDish[];
}

export interface PerPersonSplitOut {
  name: string;
  subtotal_inr: number;
  delivery_share_inr: number;
  total_inr: number;
}

export interface GroupPlacedOrderOut {
  order_id: string;
  status: string;
  restaurant_name: string;
  eta_mins: number;
  remaining_eta_mins: number;
  subtotal_inr: number;
  delivery_fee_inr: number;
  total_inr: number;
  items: OrderItemOut[];
  timeline: OrderEventOut[];
  per_person_split: PerPersonSplitOut[];
}

export interface GroupDishOut {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: "veg" | "egg" | "nonveg" | string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number;
  eta_mins?: number | null;
  blocked_reason?: string | null;
}

export interface GroupMenuOut {
  restaurant_id: string;
  restaurant_name: string;
  cuisine: string;
  combined_allergens: string[];
  safe_dishes: GroupDishOut[];
  blocked_dishes: GroupDishOut[];
  blocked_count: number;
}

export interface GroupSessionHostOut {
  code: string;
  share_url: string;
  host_name: string;
  city: string;
  is_active: boolean;
  expires_at: string;
  participants: GroupParticipantOut[];
  combined_allergens: string[];
  cart: CartOut;
  per_person_split: PerPersonSplitOut[];
}

export interface GroupSessionPublicOut {
  code: string;
  host_name: string;
  city: string;
  is_active: boolean;
  expires_at: string;
  current_restaurant_id: string | null;
  current_restaurant_name: string | null;
  restaurant?: GroupRestaurantSummaryOut | null;
  participants: GroupParticipantOut[];
  combined_allergens: string[];
  cart: CartOut;
  per_person_split: PerPersonSplitOut[];
  restaurants: GroupRestaurantSummaryOut[];
  placed_order?: GroupPlacedOrderOut | null;
}
