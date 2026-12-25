import { Outlined } from "bisheng-icons";
import { KnowledgeSpace } from "~/api/knowledge";
import { DynamicEllipsisName } from "./DynamicEllipsisName";

interface KnowledgeSpaceItemProps {
  space: KnowledgeSpace;
  isActive: boolean;
  type: "created" | "joined" | "department";
  onSelect: (space: KnowledgeSpace) => void;
}

/** Compact drawer row: tapping it switches spaces. Space actions live on the card row and file page. */
export default function KnowledgeSpaceItem({ space, isActive, type, onSelect }: KnowledgeSpaceItemProps) {
  return (
    <div className="flex flex-col gap-0.5">
      <div
        data-ee-row
        className={`group flex items-center justify-between h-9 px-2 rounded-lg cursor-pointer border ${
          isActive ? "bg-[#EEEEEE] border-transparent" : "border-transparent hover:bg-[#F4F4F4]"
        }`}
        style={{
          transitionProperty: "background-color",
          transitionDuration: "350ms",
          transitionTimingFunction: "ease-in-out",
        }}
        onClick={() => onSelect(space)}
      >
        <div className="flex items-center flex-1">
          <div className="flex-shrink-0 flex items-center justify-center size-5 rounded-md">
            {type === "department" ? (
              <Outlined.City className={`size-4 ${isActive ? "text-text-1" : "text-text-3"}`} />
            ) : (
              <Outlined.Notebook className={`size-4 ${isActive ? "text-text-1" : "text-text-3"}`} />
            )}
          </div>

          <DynamicEllipsisName
            name={space.name}
            textClassName={`text-[14px] leading-5 text-text-1 ${isActive ? "font-semibold" : ""}`}
            trailing={
              space.isPinned ? <Outlined.Pin className="size-3 shrink-0 text-text-3" aria-hidden /> : null
            }
          />
        </div>
      </div>
    </div>
  );
}
