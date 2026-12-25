/**
 * F035 Track H: chip row above the textarea (spec §1, fig.7). Shows the
 * current task context — selected skills, knowledge spaces / org KBs and
 * attached files — each removable via "x". Tools never produce chips.
 */

export interface ContextAttachmentFile {
    clientId: string;
    name: string;
    isUploading?: boolean;
    file_id?: string;
    filepath?: string;
    filename?: string;
    file_name?: string;
    parsing_status?: string;
    /** Folder upload: path relative to the picked folder, e.g. `年报/2024/Q1.xlsx`. */
    relative_path?: string;
}

export interface AttachmentGroup<T extends ContextAttachmentFile = ContextAttachmentFile> {
    key: string;
    /** Root directory of a folder upload; undefined for a loose file. */
    folderName?: string;
    files: T[];
    isUploading: boolean;
}

/**
 * Collapse each uploaded folder into a single group keyed by its ROOT directory.
 *
 * A folder upload is capped at 100 files; rendering one chip each would bury the
 * textarea and make "remove this folder" a hundred clicks. Loose files keep
 * their own chip so single-file behaviour is unchanged.
 */
export function groupAttachmentsByFolder<T extends ContextAttachmentFile>(files: T[]): AttachmentGroup<T>[] {
    const groups: AttachmentGroup<T>[] = [];
    const byFolder = new Map<string, AttachmentGroup<T>>();

    for (const file of files) {
        const root = (file.relative_path || '').split('/')[0];
        // A relative_path with no separator is a loose file, not a folder.
        const isInFolder = !!root && (file.relative_path || '').includes('/');
        if (!isInFolder) {
            groups.push({ key: `att-${file.clientId}`, files: [file], isUploading: !!file.isUploading });
            continue;
        }
        const existing = byFolder.get(root);
        if (existing) {
            existing.files.push(file);
            existing.isUploading = existing.isUploading || !!file.isUploading;
            continue;
        }
        const group: AttachmentGroup<T> = {
            key: `folder-${root}`,
            folderName: root,
            files: [file],
            isUploading: !!file.isUploading,
        };
        byFolder.set(root, group);
        groups.push(group);
    }
    return groups;
}
