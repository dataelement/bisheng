import { Outlined } from "bisheng-icons";
import { File } from "lucide-react";

export type FileType =
    | 'pdf'
    | 'doc'
    | 'docx'
    | 'ppt'
    | 'pptx'
    | 'md' | 'html' | 'txt'
    | 'jpg'
    | 'jpeg'
    | 'png'
    | 'bmp'
    | 'csv'
    | 'xls'
    | 'xlsx'
    | 'wps'
    | 'dps'
    | 'et';

export const getFileTypebyFileName = (fileName: string) => {
    return fileName ? fileName.split('.').pop()?.toLocaleLowerCase() as FileType : '';
}
// Map an uploaded file's extension to a bisheng outlined file-type icon.
// Anything not listed falls back to the generic Outlined.File icon.
const FILE_TYPE_ICONS: Record<string, typeof Outlined.File> = {
    // FileExcel
    xls: Outlined.FileExcel,
    xlsx: Outlined.FileExcel,
    csv: Outlined.FileExcel,
    et: Outlined.FileExcel,
    // FilePdf
    pdf: Outlined.FilePdf,
    ppt: Outlined.FilePdf,
    dps: Outlined.FilePdf,
    // FileTxt
    txt: Outlined.FileTxt,
    // FileWord
    doc: Outlined.FileWord,
    docx: Outlined.FileWord,
    wps: Outlined.FileWord,
    // FileImage
    png: Outlined.FileImage,
    jpg: Outlined.FileImage,
    jpeg: Outlined.FileImage,
    bmp: Outlined.FileImage,
    // FileEditing
    md: Outlined.FileEditing,
    // File (generic)
    html: Outlined.File,
};

/** Outlined icon component for a file name, generic `File` when unmapped. */
export const getFileTypeIcon = (fileName: string): typeof Outlined.File =>
    FILE_TYPE_ICONS[getFileTypebyFileName(fileName)] ?? Outlined.File;

// Whether an attachment should render as a picture. Judged by filename rather
// than any stored MIME type: older messages don't carry one, and the upload
// endpoints disagree on where they put it — the name is always there, and this
// keeps the decision aligned with the icon shown for the same file.
const IMAGE_FILE_TYPES = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg']);

export const isImageFileName = (fileName?: string): boolean =>
    IMAGE_FILE_TYPES.has(getFileTypebyFileName(fileName ?? ''));
