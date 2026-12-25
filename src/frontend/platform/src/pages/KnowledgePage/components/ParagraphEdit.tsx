// @ts-strict-ignore

// JSON数据转换函数
export const convertJsonData = (inputObj: Record<string, any>) => {
    try {
        const result = []

        // 遍历输入对象的每个键值对
        for (const [key, value] of Object.entries(inputObj)) {
            // 解析 key 获取 page 和 label
            const keyParts = key.split('-')
            const page = parseInt(keyParts[0])
            const label = keyParts.slice(1).map(num => parseInt(num))

            result.push({
                id: key,
                label: label,
                page: page,
                txt: value.text,
                part_id: value.part_id // 保留用于排序
            })
        }

        // 按 part_id 从小到大排序
        result.sort((a, b) => a.part_id - b.part_id)

        // 移除临时的 part_id 字段
        const finalResult = result.map(({ part_id, ...rest }) => rest)

        return finalResult
    } catch (error) {
        console.error('Preview data conversion failed:', error)
        return []
    }
}
