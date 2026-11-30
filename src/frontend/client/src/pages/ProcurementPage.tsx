import { AdvisorChooser } from '~/components/zhgyl/AdvisorChooser';

export function ProcurementPage() {
  return (
    <div className="dsh-chat-surface" data-assistant-home="true">
      <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-auto">
        <div className="dsh-chat-landing">
          <div className="dsh-chat-hero">
            <AdvisorChooser />
          </div>
        </div>
      </div>
    </div>
  );
}
