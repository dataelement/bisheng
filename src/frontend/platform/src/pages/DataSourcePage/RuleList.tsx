import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import type { DataRule, DataTable } from "@/controllers/API/dataSource";
import { Button, Dropdown, DropdownItem, DropdownSeparator, StateView, Tag } from "@bisheng/ui";
import { DragDropContext, Draggable, Droppable, type DropResult } from "@hello-pangea/dnd";
import { Outlined } from "bisheng-icons";
import { useTranslation } from "react-i18next";
import { moved } from "./ruleModel";
import { useRuleText } from "./useRuleText";

interface RuleListProps {
  table: DataTable;
  rules: DataRule[];
  loading: boolean;
  failed: boolean;
  busy: boolean;
  /** The rule under the pointer, here or in the field grid. */
  pointed: number | null;
  onPoint: (index: number | null) => void;
  onRetry: () => void;
  onAdd: () => void;
  onEdit: (index: number) => void;
  onDelete: (index: number) => void;
  onReorder: (rules: DataRule[]) => void;
}

const ROW = "grid min-h-12 grid-cols-[20px_24px_minmax(0,1fr)_minmax(0,1.2fr)_88px_32px] items-center gap-2 py-1.5";

/** The order is the matching order, and the numbers are the column heads of the field grid. */
export function RuleList(props: RuleListProps) {
  const { table, rules, loading, failed, busy, pointed, onPoint, onRetry, onAdd, onEdit, onDelete, onReorder } = props;
  const { t } = useTranslation("dataSource");
  const text = useRuleText();
  // Whoever comes after a rule for everyone is never reached.
  const last = rules.findIndex((rule) => rule.body.subjects.some((item) => item.type === "everyone"));
  const move = (from: number, to: number) => from !== to && onReorder(moved(rules, from, to));
  const handleDragEnd = ({ source, destination }: DropResult) => destination && move(source.index, destination.index);

  return (
    <section className="mt-6" aria-label={t("whoCanSee")}>
      <div className="flex items-end gap-4">
        <div className="mr-auto min-w-0">
          <h4 className="text-h4 font-medium">{t("whoCanSee")}</h4>
          <p className="mt-0.5 text-body-sm text-text-3">{t("rulesHint")}</p>
        </div>
        <Button variant="outlined" color="default" icon={<Outlined.Plus />} disabled={loading || failed || busy} onClick={onAdd}>
          {t("addRule")}
        </Button>
      </div>
      {loading && <LoadingState size="panel" />}
      {failed && <StateView size="panel" title={t("loadFailed")} action={<Button onClick={onRetry}>{t("retry")}</Button>} />}
      {!loading && !failed && (
        <DragDropContext onDragEnd={handleDragEnd}>
          <Droppable droppableId="rules">
            {(area) => (
              <ol ref={area.innerRef} {...area.droppableProps} className="mt-3 border-t border-border-base text-body">
                {rules.map((rule, index) => {
                  const subjects = rule.body.subjects.map(text.subject).join(t("listSeparator"));
                  const rows = text.rows(rule, table);
                  const unreachable = last >= 0 && index > last;
                  return (
                    <Draggable key={rule.id ?? index} draggableId={rule.id ?? String(index)} index={index} isDragDisabled={busy || rules.length < 2}>
                      {(item, { isDragging }) => (
                        <li ref={item.innerRef} {...item.draggableProps} onMouseEnter={() => onPoint(index)} onMouseLeave={() => onPoint(null)}
                          className={`${ROW} border-b border-border-base ${isDragging ? "rounded-md bg-bg-page shadow-popup" : pointed === index ? "bg-fill-1" : ""}`}>
                          <span {...item.dragHandleProps} aria-label={t("dragRule", { order: index + 1 })}
                            className={`flex justify-center text-text-4 ${rules.length < 2 ? "invisible" : "hover:text-text-2"}`}>
                            <Outlined.Drag size={16} aria-hidden />
                          </span>
                          <span className="text-center font-medium tabular-nums text-text-2">{index + 1}</span>
                          <button type="button" className="min-w-0 text-left hover:text-primary" disabled={busy} onClick={() => onEdit(index)}>
                            <span className={`block truncate ${unreachable ? "text-text-3" : ""}`} title={subjects}>{subjects}</span>
                            {rule.name && <span className="block truncate text-caption text-text-3">{rule.name}</span>}
                          </button>
                          <span className="truncate text-text-2" title={rows}>{rows}</span>
                          <span className="text-right">
                            {rule.broken ? <Tag size="small" color="danger">{t("broken")}</Tag>
                              : unreachable && <Tag size="small">{t("unreachable")}</Tag>}
                          </span>
                          <Dropdown align="end" menu={
                            <>
                              <DropdownItem onSelect={() => onEdit(index)}>{t("edit")}</DropdownItem>
                              <DropdownItem disabled={index === 0} onSelect={() => move(index, index - 1)}>{t("moveUp")}</DropdownItem>
                              <DropdownItem disabled={index === rules.length - 1} onSelect={() => move(index, index + 1)}>{t("moveDown")}</DropdownItem>
                              <DropdownSeparator />
                              <DropdownItem danger onSelect={() => onDelete(index)}>{t("delete")}</DropdownItem>
                            </>
                          }>
                            <Button variant="text" color="default" iconOnly disabled={busy} aria-label={t("ruleActions", { order: index + 1 })}>
                              <Outlined.More />
                            </Button>
                          </Dropdown>
                        </li>
                      )}
                    </Draggable>
                  );
                })}
                {area.placeholder}
                {last < 0 && (
                  <li className={`${ROW} text-text-3`}>
                    <span className="col-start-3">{t(rules.length ? "everyoneElse" : "subject.everyone")}</span>
                    <span>{t("seesNothing")}</span>
                  </li>
                )}
              </ol>
            )}
          </Droppable>
        </DragDropContext>
      )}
    </section>
  );
}
