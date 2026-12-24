import { useEffect, useRef, useState } from "react";
import { Camera } from "lucide-react";
import { Outlined } from 'bisheng-icons';
import { resolveUserAvatarUrl } from '@bisheng/identity';
import { useQueryClient } from "@tanstack/react-query";
import { Button, Switch, Tooltip } from '@bisheng/ui';
import { uploadUserAvatarFileApi, type NicknameProfile } from "~/api/user";
import { NotificationSeverity } from "~/common";
import { UserAvatar } from "~/components/ui/Avatar";
import { useLocalize } from "~/hooks";
import { useToastContext } from "~/Providers";
// Moved verbatim from the retired AccountInfoDialog — store.user is a frozen legacy atom (ledger #5), no new atoms added.
// eslint-disable-next-line no-restricted-imports
import { useSetRecoilState } from "recoil";
import store from "~/store";
import { QueryKeys } from "~/types/chat";
import type { TUser } from '~/types/chat';
import { PasswordForm } from "./PasswordForm";
import { NicknameEditor } from './NicknameEditor';
import { setChatDiagnosticsEnabled, useChatDiagnosticsEnabled } from "~/utils/chatDiagnostics";
import { copyText } from '~/utils';

const accountFieldLabelClassName = 'mb-1 text-[14px] text-[#86909c]';
// Offset the small button's 5px icon inset to keep 8px of visual spacing.
const inlineActionClassName = '-ms-[0.3125rem] shrink-0 text-text-3';

export interface AccountSectionProps {
    userId?: string;
    username: string;
    account?: string | null;
    avatarUrl: string;
}

/** Basic info (avatar + username) and security settings (password), formerly AccountInfoDialog. */
export function AccountSection({ userId, username, account, avatarUrl }: AccountSectionProps) {
    const localize = useLocalize();
    const diagnostics = useChatDiagnosticsEnabled();
    const editNicknameLabel = localize('accountIdentity.editNickname');
    const copyAccountLabel = localize('accountIdentity.copyAccount');
    const { showToast } = useToastContext();
    const queryClient = useQueryClient();
    const setUser = useSetRecoilState(store.user);
    const [isEditing, setIsEditing] = useState(false);
    const [isEditingNickname, setIsEditingNickname] = useState(false);
    const [currentNickname, setCurrentNickname] = useState(username);
    const [uploadingAvatar, setUploadingAvatar] = useState(false);
    const fileInputRef = useRef<HTMLInputElement | null>(null);
    const handleDiagnosticsChange = (next: boolean) => {
        try {
            setChatDiagnosticsEnabled(next);
        } catch {
            showToast({ message: localize("chatDiagnostics.settingFailed"), severity: NotificationSeverity.ERROR });
        }
    };
    const handleCopyAccount = async () => {
        if (!account) return;
        try {
            await copyText(account);
            showToast({ message: localize('accountIdentity.accountCopied'), severity: NotificationSeverity.SUCCESS });
        } catch {
            showToast({ message: localize('accountIdentity.copyFailed'), severity: NotificationSeverity.WARNING });
        }
    };
    useEffect(() => { setCurrentNickname(username); }, [username]);

    const handleNicknameSaved = (profile: NicknameProfile) => {
        setCurrentNickname(profile.user_name);
        setIsEditingNickname(false);
        const update = (previous: TUser) => String(previous.id) === String(profile.user_id)
            ? { ...previous, username: profile.user_name, name: profile.user_name, external_id: profile.external_id }
            : previous;
        setUser(previous => previous ? update(previous) : previous);
        queryClient.setQueryData<TUser>([QueryKeys.user], previous => previous ? update(previous) : previous);
        // Refresh is optional after the committed result is already visible.
        void queryClient.invalidateQueries({ queryKey: [QueryKeys.user] }).catch((error: unknown) => {
            console.warn('Account refresh after nickname update failed', error instanceof Error ? error.name : typeof error);
        });
        showToast({ message: localize('accountIdentity.nicknameSaved'), severity: NotificationSeverity.SUCCESS });
    };

    const handleAvatarChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
        const input = e.currentTarget;
        const file = input.files?.[0];
        if (!file || userId == null || uploadingAvatar) return;

        const allowedTypes = ["image/jpeg", "image/png", "image/webp", "image/gif"];
        if (!allowedTypes.includes(file.type)) {
            showToast({
                message: localize("com_account_info_toast_images_only"),
                severity: NotificationSeverity.WARNING,
            });
            input.value = "";
            return;
        }

        setUploadingAvatar(true);
        try {
            const { avatar } = await uploadUserAvatarFileApi(file);
            const viewUrl = resolveUserAvatarUrl(avatar, __APP_ENV__.BASE_URL);
            if (!viewUrl) {
                throw new Error("missing avatar url in response");
            }
            const update = (previous: TUser | undefined) =>
                previous && String(previous.id) === String(userId)
                    ? { ...previous, avatar: viewUrl }
                    : previous;
            setUser(update);
            queryClient.setQueryData<TUser>([QueryKeys.user], update);
            void queryClient.invalidateQueries({ queryKey: [QueryKeys.user], exact: true });
            showToast({
                message: localize("com_account_info_toast_avatar_updated"),
                severity: NotificationSeverity.SUCCESS,
            });
        } catch (error) {
            console.error("upload avatar error", error);
            showToast({
                message: localize("com_account_info_toast_avatar_upload_failed"),
                severity: NotificationSeverity.WARNING,
            });
        } finally {
            input.value = "";
            setUploadingAvatar(false);
        }
    };

    return (
        <div className="flex flex-col gap-5">
            <input
                ref={fileInputRef}
                type="file"
                accept="image/jpeg,image/png,image/webp,image/gif"
                className="hidden"
                onChange={handleAvatarChange}
            />

            <section className="flex flex-col gap-4">
                <div className="flex items-start gap-4 pb-4">
                    <button
                        type="button"
                        onClick={() => fileInputRef.current?.click()}
                        title={localize("com_account_info_change_avatar")}
                        disabled={userId == null || uploadingAvatar}
                        className="group relative shrink-0 rounded-full outline-none focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-2"
                    >
                        <UserAvatar className="size-14 ring-1 ring-[#f2f3f5]" src={avatarUrl} name={currentNickname} />
                        <div className="absolute inset-0 flex items-center justify-center rounded-full bg-[rgba(0,0,0,0.55)] opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100">
                            <Camera className="size-6 text-white" aria-hidden />
                        </div>
                    </button>
                    <dl className="min-w-0 flex-1 pt-1">
                        <dt className={accountFieldLabelClassName}>{localize('accountIdentity.nickname')}</dt>
                        <dd className="grid grid-cols-1">
                            {/* Reserve the editor's height even when its actions wrap onto another line. */}
                            <div className="col-start-1 row-start-1 aria-hidden:invisible" aria-hidden={!isEditingNickname}>
                                <NicknameEditor
                                    key={isEditingNickname ? 'editing' : 'display'}
                                    nickname={currentNickname}
                                    autoFocus={isEditingNickname}
                                    onCancel={() => setIsEditingNickname(false)}
                                    onSaved={handleNicknameSaved}
                                />
                            </div>
                            {!isEditingNickname && (
                                <div className="col-start-1 row-start-1 flex min-h-8 items-center gap-2 self-start">
                                    <span className="min-w-0 truncate text-body text-text-1" title={currentNickname}>{currentNickname}</span>
                                    <Tooltip content={editNicknameLabel}>
                                        <Button
                                            type="button"
                                            size="small"
                                            variant="text"
                                            color="default"
                                            iconOnly
                                            aria-label={editNicknameLabel}
                                            className={inlineActionClassName}
                                            onClick={() => setIsEditingNickname(true)}
                                        >
                                            <Outlined.Edit aria-hidden />
                                        </Button>
                                    </Tooltip>
                                </div>
                            )}
                        </dd>
                    </dl>
                </div>
                <dl className="min-w-0 pb-5">
                    <dt className={accountFieldLabelClassName}>{localize('accountIdentity.account')}</dt>
                    <dd className="flex items-center gap-2">
                        <span className="min-w-0 whitespace-pre-wrap break-words text-body text-text-1" data-testid="account-info-account">
                            {account || localize('accountIdentity.noAccount')}
                        </span>
                        <Tooltip content={copyAccountLabel}>
                            <Button
                                type="button"
                                size="small"
                                variant="text"
                                color="default"
                                iconOnly
                                disabled={!account}
                                aria-label={copyAccountLabel}
                                className={inlineActionClassName}
                                onClick={() => void handleCopyAccount()}
                            >
                                <Outlined.Copy aria-hidden />
                            </Button>
                        </Tooltip>
                    </dd>
                </dl>
            </section>

            <section className="flex flex-col gap-4">
                {!isEditing ? (
                    <div className="flex items-center justify-between gap-4">
                        <div className="min-w-0">
                            <div className={accountFieldLabelClassName}>{localize("com_auth_password")}</div>
                            <div className="text-[14px] tracking-[0.12em] text-[#1d2129]">
                                ••••••••••••••••
                            </div>
                        </div>
                        <button
                            type="button"
                            onClick={() => setIsEditing(true)}
                            className="h-8 shrink-0 rounded-md border border-[#e5e6eb] bg-white px-4 text-[14px] text-[#1d2129] transition-colors hover:bg-[#f7f8fa]"
                        >
                            {localize("com_account_info_edit")}
                        </button>
                    </div>
                ) : (
                    <PasswordForm onCancel={() => setIsEditing(false)} onSuccess={() => setIsEditing(false)} />
                )}
            </section>
            <section className="flex items-center justify-between gap-4">
                <div>
                    <div className="text-body text-text-1">{localize("chatDiagnostics.title")}</div>
                    <p className="text-caption text-text-3">{localize("chatDiagnostics.hint")}</p>
                </div>
                <Switch
                    aria-label={localize("chatDiagnostics.title")}
                    checked={diagnostics}
                    onCheckedChange={handleDiagnosticsChange}
                />
            </section>
        </div>
    );
}
