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
}

export interface CartOut {
  is_empty: boolean;
  restaurant_id: string | null;
  restaurant_name: string | null;
  items: CartItemOut[];
  subtotal_inr: number;
  delivery_fee_inr: number;
  total_inr: number;
  user_budget_inr: number;
  over_budget: boolean;
  eta_mins: number | null;
}

export interface OrderItemOut {
  dish_id: string;
  dish_name: string;
  unit_price_inr: number;
  quantity: number;
  line_total_inr: number;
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

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  tool_calls?: ToolCallTrace[];
  preview?: OrderPreviewOut | null;
  usage?: UsageMeta | null;
  isStreaming?: boolean;
}
