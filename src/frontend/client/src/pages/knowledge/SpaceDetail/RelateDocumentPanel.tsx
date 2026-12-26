import { type SimilarDocumentsServices } from '@bisheng/knowledge';
import { dismissSimilarApi, getVersionRecommendationsApi, mergeIntoCurrentApi, searchVersionSourcesApi } from '~/api/knowledge';

export const clientSimilarDocumentsServices: SimilarDocumentsServices = {
  getRecommendations: getVersionRecommendationsApi,
  searchDocuments: searchVersionSourcesApi,
  relate: (fileId, documentId, signal) => mergeIntoCurrentApi({ current_knowledge_file_id: fileId, source_document_id: documentId }, signal),
  dismiss: dismissSimilarApi,
};
