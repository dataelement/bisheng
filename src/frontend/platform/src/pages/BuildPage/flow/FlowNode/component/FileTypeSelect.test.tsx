import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import FileTypeSelect from './FileTypeSelect'

vi.mock('@/contexts/locationContext', async () => ({
    locationContext: (await import('react')).createContext({ appConfig: { enableMediaUpload: true } }),
}))

afterEach(cleanup)

it.each([/pdf, .*csv, .*pptx$/, /mp3, .*webm$/])('shows the complete clipped format list for %s', async pattern => {
    const onChange = vi.fn()
    render(<FileTypeSelect data={{ label: 'Formats', value: 'all' }} onChange={onChange} />)
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' })
    const formats = await screen.findByText(pattern)
    Object.defineProperties(formats, { scrollWidth: { value: 350 }, clientWidth: { value: 200 } })
    fireEvent.pointerEnter(formats)
    fireEvent.pointerMove(formats)
    expect(await screen.findByRole('tooltip')).toHaveTextContent(formats.textContent!)
    expect(onChange).not.toHaveBeenCalled()
})
