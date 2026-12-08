import request from '@/controllers/request'
import type { ModelVisionRow } from './modelPricing'

export type SystemModelKey = 'linsight_llm' | 'knowledge_llm' | 'assistant_llm' | 'evaluation_llm' | 'workflow_llm'
export const saveModelVision = (modelId: number, vision: boolean): Promise<ModelVisionRow> =>
    request.put(`/api/v1/dsh/admin/models/${modelId}/vision`, { vision }, { silent: true })
