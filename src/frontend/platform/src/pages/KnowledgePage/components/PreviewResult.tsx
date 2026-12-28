// @ts-strict-ignore
import { FileIcon } from "@/components/bs-icons/file";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { Select } from "@bisheng/ui";
import { delChunkInPreviewApi,previewFileSplitApi,updatePreviewChunkApi } from "@/controllers/API";
import type { FilePreviewChanges, ProcessingPlanReference } from "@/controllers/API/knowledgeProcessing";
import { handleUiRequest } from "@/controllers/request";
import { cn } from "@/util/utils";
import { useEffect,useMemo,useRef,useState } from "react";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router-dom";
import { resolveKnowledgeParseFailure } from "../knowledgeParseFailureMessage";
import useKnowledgeStore from "../useKnowledgeStore";
import PreviewFile from "./PreviewFile";
import PreviewParagraph from "./PreviewParagraph";
import { buildMediaUploadPreviewData,isMediaUploadSuffix,type RichPreviewData } from "./RichPreviewFile";

export interface ProcessingPreview {
  reference: ProcessingPlanReference;
  onChange: (draft: FilePreviewChanges | undefined) => void;
}

interface IProps {
  processing?: ProcessingPreview;
  editable?: boolean;
  rules: any;
  step: number;
  /** 刷新 */
  previewCount: number;
  applyEachCell: boolean;
  cellGeneralConfig: any;
  handlePreviewResult: (isSuccess: boolean) => void;
  kId?: string | number;
  showPreview?: boolean;
  onDeleteFile?: (filePath: string) => void;
  onFileTypeChange?: (fileType: 'file' | 'table') => void;
}
export type Partition = {
  [key in string]: { text: string, type: string, part_id: string }
}
function previewCachePath(file, showPreview: boolean) {
  if (file.previewFileId == null) return file.filePath;
  const source = showPreview && file.previewUrl ? 'converted' : 'original';
  return `knowledge-preview-file:${file.previewFileId}:${source}`;
}

export default function PreviewResult({
  processing, editable = true, showPreview, previewCount, rules, resultFiles, step, applyEachCell, cellGeneralConfig, kId, handlePreviewResult, onDeleteFile, onFileTypeChange
}: IProps) {
  const { id } = useParams()
  const { t } = useTranslation(['knowledge', 'bs']);
  const selectLabels = useSelectLabels();

  const [chunks, setChunks] = useState([]) // 当前文件分块
  const [partitions, setPartitions] = useState<Partition>(null) // 当前文件分区
  const [selectId, setSelectId] = useState(''); // 当前选择文件id
  const [syncChunksSelectId, setSelectIdSyncChunks] = useState(''); // 当前选择文件id(与chunk更新保持同步)
  const [etl, setEtl] = useState<string>('')
  const [mediaPreviewData, setMediaPreviewData] = useState<RichPreviewData | null>(null)
  const [previewErrorMessage, setPreviewErrorMessage] = useState('')
  useEffect(() => {
    const file = rules.fileList[0]
    setSelectId(file.id)
  }, [])
  const currentFile = useMemo(() => rules.fileList.find(file => file.id === selectId), [rules.fileList, selectId])
  useEffect(() => {
    if (currentFile) onFileTypeChange?.(currentFile.fileType === 'table' ? 'table' : 'file')
  }, [currentFile?.fileType, selectId, onFileTypeChange])
  const [fileViewUrl, setFileViewUrl] = useState<{ load: boolean; url: string }>({ load: true, url: '' }) // 当前选择文件预览url

  const [loading, setLoading] = useState(false)
  const draft = useRef<FilePreviewChanges | null>(null)
  const prevPreviewCountMapRef = useRef({})
  useEffect(() => {
    if (!selectId) return;

    draft.current = null;
    processing?.onChange(undefined);
    setLoading(true);
    setFileViewUrl({ load: true, url: '' });
    setChunks([]);
    setMediaPreviewData(null);
    setPreviewErrorMessage('');

    // 合并配置（与原逻辑一致）
    const { fileList, pageHeaderFooter, chunkOverlap, chunkSize, enableFormula, forceOcr, knowledgeId, retainImages, separator, separatorRule, splitMode, hierarchyLevel, appendTitle, maxChunkSize } = rules;
    const currentFile = fileList.find(file => file.id === selectId);
    const previewSource = showPreview && currentFile.previewUrl ? 'converted' : 'original';
    const previewPath = previewCachePath(currentFile, !!showPreview);
    const normalizeSeparators = (arr) => (arr || []).map((s) =>
      typeof s === 'string' ? s.replace(/\\n/g, '\n') : s
    );

    // 存储当前请求的 cancel 函数，用于组件卸载时取消
    let cancelFn;

    // 调用 SSE 版本的接口
    cancelFn = previewFileSplitApi(
      {
        ...(processing && { processing_plan: processing.reference }),
        cache: prevPreviewCountMapRef.current[currentFile.id] === previewCount,
        knowledge_id: id || kId,
        file_list: [{
          file_path: previewPath,
          ...(currentFile.previewUploadRef ? { preview_upload_ref: currentFile.previewUploadRef } : {}),
          ...(currentFile.previewFileId != null ? { preview_file_id: currentFile.previewFileId, preview_source: previewSource } : {}),
          excel_rule: applyEachCell ? currentFile.excelRule : { ...cellGeneralConfig }
        }],
        separator: normalizeSeparators(separator),
        separator_rule: separatorRule,
        chunk_size: Number(chunkSize),
        chunk_overlap: Number(chunkOverlap),
        retain_images: retainImages,
        enable_formula: enableFormula,
        force_ocr: forceOcr,
        filter_page_header_footer: pageHeaderFooter ? 1 : 0,
        split_mode: splitMode,
        hierarchy_level: Number(hierarchyLevel),
        append_title: appendTitle,
        max_chunk_size: Number(maxChunkSize)
      },
      (eventType, data) => {
        if (processing && eventType === 'completed') {
          if (!data.preview_id || !data.chunks?.length) {
            eventType = 'error';
            data = { code: 10952 };
          } else {
            draft.current = { preview_id: data.preview_id, changes: [] };
          }
        }
        switch (eventType) {
          case 'processing':
            break;
          case 'completed':
            setEtl(data.parse_type)
            setPreviewErrorMessage('');
            // 记录该文件已在当前 previewCount 下解析过,下次切回时走缓存
            prevPreviewCountMapRef.current[currentFile.id] = previewCount;
            // 解析完成：处理结果（对应原 .then(res) 逻辑）
            handlePreviewResult(true);
            setChunks(data.chunks.map(chunk => ({
              bbox: chunk.metadata.bbox,
              activeLabels: {},
              chunkIndex: chunk.metadata.chunk_index,
              page: chunk.metadata.page,
              text: chunk.text,
              navPath: chunk.metadata.nav_path,
              navDepth: chunk.metadata.nav_depth,
              isHeading: chunk.metadata.is_heading
            })));
            setSelectIdSyncChunks(selectId);
            setFileViewUrl({ load: false, url: data.file_url });
            if (currentFile?.suffix && isMediaUploadSuffix(currentFile.suffix)) {
              setMediaPreviewData(buildMediaUploadPreviewData(
                currentFile.originalUrl || currentFile.filePath,
                data.file_url,
                currentFile.suffix,
              ));
            } else {
              setMediaPreviewData(null);
            }
            setPartitions(data.partitions);
            setLoading(false);
            break;
          case 'error':
            // 解析错误：处理错误（对应原 error 回调逻辑）
            handlePreviewResult(false);
            setMediaPreviewData(null);
            setFileViewUrl({ load: false, url: '' });
            setPreviewErrorMessage(
              resolveKnowledgeParseFailure(data, t) ?? t('previewFailed', { ns: 'knowledge' }),
            );
            setLoading(false);
            // 原错误处理逻辑：支持的文件类型显示原文件预览
            if (["pdf", "txt", "md", "html", "docx", "png", "jpg", "jpeg", "bmp"].includes(currentFile.suffix)) {
              setFileViewUrl({ load: false, url: currentFile.originalUrl || currentFile.filePath });
            }
            console.error('Preview parsing failed:', data.code, data.message);
            break;
          case 'canceled':
            // 被新请求取消：关闭 loading
            setLoading(false);
            break;
        }
      }
    );

    // 组件卸载时取消请求
    return () => {
      if (cancelFn) {
        cancelFn(); // 取消当前 SSE 连接
      }
    };

  }, [selectId, previewCount]);

  // Blur can precede Confirm in the same interaction. Record the edit synchronously.
  const changeDraft = (index: number, text: string | null) => {
    if (!draft.current || !processing) return;
    const changes = draft.current.changes.filter(change => change.chunk_index !== index);
    changes.push({ chunk_index: index, text });
    draft.current = { ...draft.current, changes };
    processing.onChange(draft.current);
    setChunks(current => text === null
      ? current.filter(chunk => chunk.chunkIndex !== index)
      : current.map(chunk => chunk.chunkIndex === index ? { ...chunk, text } : chunk));
  };

  const handleDelete = async (chunkIndex: number, text: string) => {
    const filePath = previewCachePath(currentFile, !!showPreview)
    await delChunkInPreviewApi({
      knowledge_id: id || kId,
      file_path: filePath,
      text: text,
      chunk_index: chunkIndex
    })
    const res = chunks.filter(chunk => chunk.chunkIndex !== chunkIndex)
    setChunks(res)
  }

  // 更新分段
  const selectedBbox = useKnowledgeStore((state) => state.selectedBbox);
  const handleChunkChange = (chunkIndex, text) => {
    if (processing) return changeDraft(chunkIndex, text);

    const existingBbox = chunks[chunkIndex]?.bbox ? JSON.parse(chunks[chunkIndex].bbox) : { chunk_bboxes: [] };
    const targetChunkBboxes = selectedBbox && selectedBbox.length > 0
      ? selectedBbox
      : existingBbox.chunk_bboxes;
    const bbox = {
      chunk_bboxes: targetChunkBboxes
    };

    updatePreviewChunkApi({
      knowledge_id: Number(id) || kId, file_path: previewCachePath(currentFile, !!showPreview), chunk_index: chunkIndex, text, bbox: JSON.stringify(bbox)
    })
    setChunks(chunks => chunks.map(chunk => chunk.chunkIndex === chunkIndex ? { ...chunk, text } : chunk))
  }

  return (<div className={cn("h-full flex gap-2 justify-center", "w-full")}>
    {(step === 3 || step === 2 && !previewCount) && currentFile && !loading && <PreviewFile
      urlState={fileViewUrl}
      file={currentFile}
      resultFiles={resultFiles}
      etl={etl}
      step={step}
      chunks={chunks}
      setChunks={setChunks}
      partitions={partitions}
      previewData={mediaPreviewData ?? undefined}
      previewErrorMessage={previewErrorMessage}
    />}
    {/* pr-6 pt-3 mirrors the preview column's padding (PreviewFile). */}
    <div className={cn('relative pr-6 pt-3 h-full min-h-0 flex flex-col', "w-full")}>
      {/* 下拉框 - 右上角 */}
      {(step === 3 || (step === 2 && showPreview)) && (
        <div className="flex justify-end">
          <Select
            {...selectLabels}
            className="w-72"
            aria-label={t('selectFile')}
            options={rules.fileList
              .filter(file => file.id != null && file.id !== '')
              .map(file => ({
                value: file.id,
                label: String(file.fileName ?? ''),
                icon: <FileIcon type={file.suffix} className="size-4 min-w-4" />,
              }))}
            value={selectId || null}
            // Keep the raw id: currentFile is found by strict equality.
            onChange={(value) => setSelectId(value == null ? '' : value as string)}
          />
        </div>)
      }
      {/* 其他内容 */}
      {previewErrorMessage ? (
        <p role="alert" className="text-sm leading-6 whitespace-pre-line text-gray-500">
          {previewErrorMessage}
        </p>
      ) : (
        <PreviewParagraph
          fileId={syncChunksSelectId}
          fileSuffix={currentFile?.suffix}
          previewCount={previewCount}
          className="flex-1 min-h-0"
          immediateSave={Boolean(processing)}
          canDelete={Boolean(processing) && editable}
          edit={editable && (step === 3 || (step === 2 && !showPreview))}
          loading={loading}
          chunks={chunks}
          onDel={processing ? (index: number) => changeDraft(index, null) : handleUiRequest(handleDelete)}
          onChange={handleChunkChange}
        />
      )}
    </div>
  </div>
  )
}
