import { Skeleton } from '@bisheng/ui';
import { useSkeletonVisible } from '@bisheng/ui/page-loading';
import { useTranslation } from 'react-i18next';
import { TableCell, TableRow } from './index';

interface TableSkeletonRowsProps {
    /** Match visible headers, leaving action columns empty. */
    widths: (number | string | null)[];
}

export function TableSkeletonRows({ widths }: TableSkeletonRowsProps) {
    const { t } = useTranslation('bs');
    const visible = useSkeletonVisible(true);
    if (!visible) return null;

    return Array.from({ length: 5 }, (_, row) => (
        <TableRow key={row} hoverable={false} className="pointer-events-none h-10">
            {widths.map((width, column) => (
                <TableCell key={column}>
                    {row === 0 && column === 0 && <span role="status" className="sr-only">{t('bench.loading')}</span>}
                    {width !== null && <Skeleton width={width} />}
                </TableCell>
            ))}
        </TableRow>
    ));
}
