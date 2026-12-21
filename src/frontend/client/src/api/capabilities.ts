import request from './request';

export type CapabilityKind = 'skill' | 'builtin' | 'api' | 'mcp';
export interface Capability {
  id: string;
  resource_id: number;
  kind: CapabilityKind;
  name: string;
  tool_key?: string | null;
  description: string;
  provider: string;
  ready: boolean;
  /** Personal switch; only a boolean renders a switch. */
  availability_enabled?: boolean | null;
  usage_mode?: 'optional' | 'default' | 'auto';
  /** The user has flipped this switch; "On by default" is shown only while false. */
  availability_explicit?: boolean;
  demo: boolean;
  invocation_name: string;
  trial: { scenario: 'time' | 'order' | 'inventory'; arguments: Record<string, string> } | null;
}
export interface CapabilityResult {
  tool_id: number;
  result: unknown;
  elapsed_ms: number;
  demo_data: boolean;
}
interface Envelope<T> { status_code: number; data: T }
export interface CapabilityCatalog {
  items: Capability[];
  /** The upgrade migration for this account's tenant has not finished. */
  usage_modes_migrating: boolean;
}
export async function getCapabilities(): Promise<CapabilityCatalog> {
  const response = await request.get<Envelope<{ items: Capability[]; usage_modes_migrating?: boolean }>>('/api/v1/dsh/capabilities');
  if (response.status_code !== 200 || !Array.isArray(response.data?.items)) throw new Error('Capability catalog unavailable');
  return { items: response.data.items, usage_modes_migrating: response.data.usage_modes_migrating === true };
}
export async function runCapabilityTrial(id: number, args: Record<string, string>): Promise<CapabilityResult> {
  const response = await request.post(`/api/v1/dsh/capabilities/${id}/trial`, { arguments: args }) as Envelope<CapabilityResult>;
  if (response.status_code !== 200) throw new Error('Capability trial failed');
  return response.data;
}

export async function setCapabilityAvailability(id: number, enabled: boolean): Promise<void> {
  const response = await request.put(`/api/v1/dsh/capabilities/${id}/availability`, { enabled }) as Envelope<unknown>;
  if (response.status_code !== 200) throw new Error('Capability availability update failed');
}
