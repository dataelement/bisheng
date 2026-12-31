import request from './request';

export interface CapabilityTool {
  id: number;
  name: string;
  tool_key?: string | null;
  description: string;
  /** False only while a switch kept from before group switches still closes this one tool. */
  opened: boolean;
  demo: boolean;
  trial: { scenario: 'time' | 'order' | 'inventory'; arguments: Record<string, string> } | null;
}
/** One row and one personal switch; the same unit as the composer's tool menu. */
export interface ToolGroup {
  id: string;
  resource_id: number;
  kind: 'builtin' | 'api' | 'mcp';
  name: string;
  description: string;
  availability_enabled: boolean;
  /** The user has flipped a switch here; "On by default" is shown only while false. */
  availability_explicit: boolean;
  usage_mode: 'optional' | 'default' | 'auto';
  tools: CapabilityTool[];
}
export interface CapabilityResult {
  tool_id: number;
  result: unknown;
  elapsed_ms: number;
  demo_data: boolean;
}
interface Envelope<T> { status_code: number; data: T }
export interface CapabilityCatalog {
  items: ToolGroup[];
  /** The upgrade migration for this account's tenant has not finished. */
  usage_modes_migrating: boolean;
}
export async function getCapabilities(): Promise<CapabilityCatalog> {
  const response = await request.get<Envelope<{ items: (ToolGroup | { kind: 'skill' })[]; usage_modes_migrating?: boolean }>>('/api/v1/dsh/capabilities');
  if (response.status_code !== 200 || !Array.isArray(response.data?.items)) throw new Error('Capability catalog unavailable');
  // Skills have their own endpoint; this page reads only the tool groups here.
  const items = response.data.items.filter((item): item is ToolGroup => item.kind !== 'skill');
  return { items, usage_modes_migrating: response.data.usage_modes_migrating === true };
}
export async function runCapabilityTrial(id: number, args: Record<string, string>): Promise<CapabilityResult> {
  const response = await request.post(`/api/v1/dsh/capabilities/${id}/trial`, { arguments: args }) as Envelope<CapabilityResult>;
  if (response.status_code !== 200) throw new Error('Capability trial failed');
  return response.data;
}

export async function setToolGroupAvailability(id: number, enabled: boolean): Promise<void> {
  const response = await request.put(`/api/v1/dsh/capabilities/${id}/availability`, { enabled, scope: 'group' }) as Envelope<unknown>;
  if (response.status_code !== 200) throw new Error('Capability availability update failed');
}
