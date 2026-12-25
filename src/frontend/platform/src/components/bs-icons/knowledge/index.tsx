// @ts-strict-ignore
import React, { forwardRef } from "react";
import Book from "./file-logo.svg?react";

export const BookIcon = forwardRef<
    SVGSVGElement & { className: any },
    React.PropsWithChildren<{ className?: string }>
>(({ className, ...props }, ref) => {
    return <Book ref={ref} {...props} className={className || ''} />;
});
