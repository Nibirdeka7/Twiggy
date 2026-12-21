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

export interface ToolCallTrace {
  name: string;
  args: Record<string, unknown>;
  status: string;
  latency_ms: number;
}

export interface ChatResponse {
  conversation_id: string;
  reply: string;
  tool_calls: ToolCallTrace[];
  cart: CartOut;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  tool_calls?: ToolCallTrace[];
}
