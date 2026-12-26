export const runLogsTypes = ['tool', 'flow', 'knowledge']
export const SkillMethod = {
    /** 获取input发送参数 */
    getSendParam: ({ flow, chatId, message }) => {
        const msgData = {
            chatHistory: [],
            flow_id: flow.id,
            chat_id: chatId,
            name: flow.name,
            description: flow.description || flow.desc,
            inputs: {
                data: {
                    chatId,
                    id: flow.id,
                    type: 5
                },
                input: message
            }
        } as any
        // if (formDataRef.current?.length) {
        //     msgData.inputs.data = formDataRef.current
        //     formDataRef.current = null
        // }
        // if (action === 'continue') msgData.action = action
        return msgData
    },
}
