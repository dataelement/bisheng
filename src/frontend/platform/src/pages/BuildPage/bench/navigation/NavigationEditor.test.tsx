import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { NavigationEditor } from './NavigationEditor'
import { defaults } from './layout'
const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn() }))
vi.mock('@/controllers/request', () => ({ default: api }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
vi.mock('@/components/bs-comp/permission/PermissionDialog', () => ({ PermissionDialog: () => null }))
vi.mock('@/components/bs-comp/permission/useResourceActions', () => ({
  useResourceActions: () => ({ actions: {} }),
}))
const snapshot = { tenant_id: 5, revision: '5:0:1', inherited: true, draft: null, published: defaults([]) }
beforeEach(() => {
  vi.resetAllMocks()
  api.get.mockResolvedValue(snapshot)
})
it('keeps a picker change in the draft until explicit publication and submits no display metadata', async () => {
  const user = userEvent.setup()
  const site = { kind: 'external', id: 'orders', name: 'Orders', online: true }
  api.get.mockResolvedValueOnce(snapshot).mockResolvedValueOnce({ list: [site], total: 1 })
  const updated = [...snapshot.published, { ...site, icon: '', label: '', group: 'sidebar' }]
  api.put.mockResolvedValueOnce({ ...snapshot, draft: updated, revision: '5:1:1' })
  api.post.mockResolvedValueOnce({ ...snapshot, published: updated, inherited: false, revision: '5:2:0' })
  render(<NavigationEditor tenantId={5} multiTenant />)
  await user.click(await screen.findByRole('button', { name: 'enterpriseNav.add' }))
  await user.click(await screen.findByText('Orders'))
  await user.click(screen.getByRole('button', { name: 'enterpriseNav.addDraft（1）' }))
  expect(api.put).toHaveBeenCalledWith('/api/v1/workstation/navigation/admin/draft', {
    revision: '5:0:1',
    entries: [...snapshot.published, { kind: 'external', id: 'orders', label: '', icon: '', group: 'sidebar' }],
  })
  expect(api.post).not.toHaveBeenCalled()
  expect(screen.queryByText('enterpriseNav.permission')).toBeNull()
  await user.click(screen.getByRole('button', { name: 'enterpriseNav.publish' }))
  const preview = within(screen.getByRole('dialog'))
  expect(preview.getByText('enterpriseNav.publishNote')).toBeTruthy()
  expect(preview.getAllByText('Orders')).toHaveLength(1)
  await user.click(preview.getByRole('button', { name: 'enterpriseNav.confirm' }))
  expect(api.post).toHaveBeenCalledWith('/api/v1/workstation/navigation/admin/publish', { revision: '5:1:1' })
  await screen.findByText('enterpriseNav.live')
})
it('rejects stale tenants before rendering any preview', async () => {
  render(<NavigationEditor tenantId={7} multiTenant />)
  await screen.findByRole('alert')
  expect(screen.queryByText('enterpriseNav.add')).toBeNull()
})
it('prevents a stale save from publishing after conflict', async () => {
  api.get.mockResolvedValueOnce({
    ...snapshot,
    published: snapshot.published.map((row) => ({ ...row, label: 'Alias' })),
  })
  api.put.mockRejectedValueOnce(new Error('conflict'))
  render(<NavigationEditor tenantId={5} multiTenant />)
  fireEvent.click(await screen.findByText('enterpriseNav.reset'))
  fireEvent.click(await screen.findByText('enterpriseNav.resetAction'))
  await screen.findByRole('alert')
  expect(api.post).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('enterpriseNav.refresh'))
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
})

it('previews live and draft side by side with hidden entries only on the live side', async () => {
  const user = userEvent.setup()
  const draft = snapshot.published.map((row) => (row.id === 'subscription' ? { ...row, group: 'hidden' } : row))
  api.get.mockResolvedValueOnce({ ...snapshot, draft })
  render(<NavigationEditor tenantId={5} multiTenant />)
  await user.click(await screen.findByText('enterpriseNav.previewTitle'))
  const preview = within(screen.getByRole('dialog'))
  expect(preview.getAllByText('menu.workbench1')).toHaveLength(1)
  expect(preview.getByText('enterpriseNav.willHide')).toBeInTheDocument()
  expect(preview.queryByText('enterpriseNav.confirm')).toBeNull()
  await user.click(preview.getByText('enterpriseNav.closePreview'))
  await user.click(screen.getByText('enterpriseNav.undo'))
  await user.click(within(screen.getByRole('dialog')).getByText('enterpriseNav.cancel'))
  expect(api.post).not.toHaveBeenCalled()
})

it('blocks duplicate names and skips unchanged drafts', async () => {
  const user = userEvent.setup()
  api.get.mockResolvedValueOnce({
    ...snapshot,
    published: snapshot.published.map((row) => ({ ...row, name: row.id })),
  })
  render(<NavigationEditor tenantId={5} multiTenant />)
  await user.click((await screen.findAllByText('enterpriseNav.edit'))[0])
  const input = screen.getByRole('textbox')
  await user.type(input, 'apps')
  expect(screen.getByText('enterpriseNav.save')).toBeDisabled()
  await user.clear(input)
  await user.click(screen.getByText('enterpriseNav.save'))
  expect(api.put).not.toHaveBeenCalled()
})

it('moves across groups with the keyboard and avoids a second placement', async () => {
  api.put.mockResolvedValueOnce(snapshot)
  render(<NavigationEditor tenantId={5} multiTenant />)
  fireEvent.keyDown(await screen.findByRole('button', { name: 'enterpriseNav.drag menu.workbenchApps' }), {
    key: 'ArrowDown',
  })
  const submitted = api.put.mock.calls[0][1].entries
  expect(submitted.filter((r: { id: string }) => r.id === 'apps')).toEqual([
    { ...snapshot.published[2], group: 'more' },
  ])
  expect(submitted.filter((r: { group: string }) => r.group === 'more')[0].id).toBe('apps')
  await waitFor(() => expect(screen.getByText('enterpriseNav.add')).not.toBeDisabled())
})
