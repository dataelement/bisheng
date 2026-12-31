import axios from '@/controllers/request'

const base = '/api/v1/external-apps'

interface ExternalFields {
    name: string
    description: string
    logo: string
    external_url: string
}
interface ExternalDetail extends ExternalFields {
    id: string
    revision: number
}

export function validExternalUrl(input: string) {
    const value = input.trim()
    if (!/^https?:\/\/[^/?#\\\s]/i.test(value) || input.includes('\\') ||
        Array.from(input).some(char => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127)) return false
    try {
        const { hostname, username, password } = new URL(value)
        return Boolean(hostname) && !username && !password
    } catch {
        return false
    }
}

export async function getExternalApp(id: string): Promise<ExternalDetail> {
    return await axios.get(`${base}/${id}`)
}

export async function saveExternalApp(fields: ExternalFields, id?: string, revision?: number) {
    return id ? axios.patch(`${base}/${id}`, { ...fields, revision }) : axios.post(base, fields)
}

export async function changeExternalApp(id: string, action: 'publish' | 'stop' | 'delete') {
    if (action === 'delete') return axios.delete(`${base}/${id}`)
    return axios.post(`${base}/${id}/${action}`, {})
}
