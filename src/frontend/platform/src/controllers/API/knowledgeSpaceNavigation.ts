import request from "@/controllers/request";
import type { KnowledgeSpaceInfo, PageData } from "./knowledgeSpace";

export type SpaceSection = "department" | "created" | "joined";
export type SpaceSort = "update_time" | "create_time" | "name";

const sectionPath: Record<SpaceSection, string> = {
  department: "department",
  created: "mine",
  joined: "joined",
};

export const NAVIGATION_PAGE_SIZE = 200;

export async function listNavigationSpaces(section: SpaceSection, orderBy: SpaceSort, page: number) {
  return request.get<unknown, PageData<KnowledgeSpaceInfo> | KnowledgeSpaceInfo[]>(
    `/api/v1/knowledge/space/${sectionPath[section]}`,
    { params: { order_by: orderBy, page, page_size: NAVIGATION_PAGE_SIZE } },
  );
}

export function setNavigationSpacePin(spaceId: number, pinned: boolean): Promise<boolean> {
  return request.post<unknown, boolean>(`/api/v1/knowledge/space/${spaceId}/set-pin`, {
    is_pined: pinned,
  });
}
