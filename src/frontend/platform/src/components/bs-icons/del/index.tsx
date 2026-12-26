// @ts-strict-ignore
import React, { forwardRef } from "react";
import Trash from "./Trash.svg?react";

export const TrashIcon = forwardRef<
    SVGSVGElement & { className: any },
    React.PropsWithChildren<{ className?: string }>
>((props, ref) => {
    return <Trash ref={ref} {...props} />;
});