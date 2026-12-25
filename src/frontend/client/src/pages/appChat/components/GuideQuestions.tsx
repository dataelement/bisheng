import { SuggestedQuestions } from "@bisheng/chat";
import { emitAreaTextEvent, EVENT_TYPE } from "../useAreaText";

const appearance = { list: "chat-welcome-examples-list", item: "chat-welcome-example" };

/** Suggested first questions; each full row sends its question. */
export function GuideQuestions({ questions }: { questions: readonly string[] }) {
  return (
    <div className="chat-welcome-examples app-chat-questions">
      <SuggestedQuestions
        questions={questions}
        canExecute
        appearance={appearance}
        onSelect={(word) => emitAreaTextEvent({ action: EVENT_TYPE.INPUT_SUBMIT, data: word })}
      />
    </div>
  );
}
