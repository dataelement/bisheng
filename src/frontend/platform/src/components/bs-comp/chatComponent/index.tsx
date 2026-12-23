// @ts-strict-ignore
import ChatInput from "./ChatInput";
import MessagePanne from "./MessagePanne";

export default function ChatComponent({
    stop = false,
    debug = false,
    logo = '',
    clear = false,
    questions = [],
    form = false,
    useName,
    inputForm = null,
    guideWord,
    wsUrl,
    onBeforSend,
    onClickClear,
    chat,
    loadMore,
    version,
    composerAttachments,
    composerNotice = undefined,
    composerGuard = undefined,
    composerAppearance = undefined,
    intro = undefined
}) {

    return <div className="relative h-full">
        <MessagePanne questions={questions} intro={intro} canExecute logo={logo} debug={debug} version={version} useName={useName} guideWord={guideWord} loadMore={loadMore} chat={chat}></MessagePanne>
        <ChatInput clear={clear} version={version} form={form} wsUrl={wsUrl} inputForm={inputForm} onBeforSend={onBeforSend} onClickClear={onClickClear} composerAttachments={composerAttachments} composerNotice={composerNotice} composerGuard={composerGuard} composerAppearance={composerAppearance}></ChatInput>
    </div>
};
