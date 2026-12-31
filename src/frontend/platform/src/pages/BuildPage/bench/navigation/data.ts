import request from '@/controllers/request'
import { serialized, type Entry, type Snapshot } from './layout'

const base = '/api/v1/workstation/navigation/admin'
export type Change = 'discard' | 'draft' | 'publish' | 'inherit'
export interface Candidate {
  id: string
  name: string
  kind: 'hosted' | 'external'
  icon: string
}
export async function readLayout(): Promise<Snapshot> {
  return await request.get(base)
}
export async function changeLayout(action: Change, revision: string, entries: Entry[]): Promise<Snapshot> {
  if (action === 'draft') return await request.put(base + '/draft', { revision, entries: entries.map(serialized) })
  return await request.post(base + '/' + action, { revision })
}
export async function candidates(q: string, kind: string, page: number): Promise<{list: Candidate[], total: number}> {
  return await request.get(base + '/apps', { params: { q, kind, page, page_size: 20 } })
}
