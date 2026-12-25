// @ts-strict-ignore

export interface Progress {
    id: string,
    file: File,
    fileName: string,
    progress: ProgressStatus,
    error: boolean
}

export const enum ProgressStatus {
    Await = 'await',
    Uploading = 'uploading',
    End = 'end'
}
