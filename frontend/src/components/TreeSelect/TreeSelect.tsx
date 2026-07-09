import React, { useMemo, useState } from "react"
import { TreeSelect } from "antd"
import type { TreeSelectProps } from "antd"
import { WorkerDataByLanguage } from "@clinica/types"

interface DataNode {
    id: number
    nameUz: string
}

export interface WorkerData {
    [key: string]: DataNode[]
}

interface TreeSelectComponentProps {

    
   
}

const TreeSelectComponent: React.FC<TreeSelectComponentProps> = ({
    data,
    placeholder, 
}) => {
    const treeData = useMemo(() => {
        const workerData = data
        if (!workerData || Object.keys(workerData).length === 0) {
            return []
        }
        return Object.entries(workerData).map(([category, items]) => ({
            title: category,
            value: category,
            key: category,
            children: items.map((item: any) => ({
                title: item.nameUz,
                value: item.id,
                key: item.id,
            })),
        }))
    }, [data])

    const [value, setValue] = useState<number[]>([])

    const handleChange: TreeSelectProps<number[]>["onChange"] = (newValue) => {
        const workerData = data[language]
        newValue = newValue
            .map((item) => {
                if (typeof item == "string" && workerData) {
                    Object.entries(workerData).forEach(([category, value]) => {
                        if (category === item.toString()) item = value.map((child) => child.id)
                    })
                }
                return item
            })
            .flat()

        setValue(newValue)
        onChange(newValue)
    }

    return (
        <TreeSelect
            treeData={treeData}
            value={value}
            onChange={handleChange}
            treeCheckable
            placeholder={placeholder}
            style={{ width: "100%", paddingTop: "4px" }}
            showCheckedStrategy={TreeSelect.SHOW_PARENT}
        /> 
    )
}

export default TreeSelectComponent






    




