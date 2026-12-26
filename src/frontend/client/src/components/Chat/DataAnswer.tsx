import type { ComponentProps } from "react";
import { DataAnswer as SharedAnswer, QueryDetail as SharedDetail } from "@bisheng/chat/data-answer";
import { ClientChatHost } from "./ClientChatHost";

export { parseQueryResult, toDataCall, type DataCall } from "@bisheng/chat/data-answer";

export function DataAnswer(props: ComponentProps<typeof SharedAnswer>) {
  // Most answers have no query behind them and need nothing from the host.
  return props.calls.length ? <ClientChatHost><SharedAnswer {...props} /></ClientChatHost> : <SharedAnswer {...props} />;
}

export function QueryDetail(props: ComponentProps<typeof SharedDetail>) {
  return <ClientChatHost><SharedDetail {...props} /></ClientChatHost>;
}
