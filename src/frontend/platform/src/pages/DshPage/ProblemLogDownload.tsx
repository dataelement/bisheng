import request from "@/controllers/request";
import { useState } from "react";
import { useTranslation } from "react-i18next";

export function ProblemLogDownload() {
  const { t } = useTranslation();
  const [reportId, setReportId] = useState("");
  const [message, setMessage] = useState("");

  async function download() {
    const id = reportId.trim();
    if (!id) return;
    try {
      const data = await request.get(`/api/v1/dsh/admin/problem-logs/${id}`, { silent: true });
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `problem-log-${id}.json`;
      link.click();
      URL.revokeObjectURL(url);
      setMessage("");
    } catch (error) {
      const expired =
        !!error &&
        typeof error === "object" &&
        ((error as { httpStatus?: number }).httpStatus === 404 ||
          (error as { status_code?: number }).status_code === 404);
      setMessage(expired ? t("dsh.problemLogMissing") : t("dsh.problemLogDownloadFailed"));
    }
  }

  return (
    <form
      className="flex h-full flex-col gap-4 px-6 py-5"
      onSubmit={(event) => {
        event.preventDefault();
        void download();
      }}
    >
      <label className="flex max-w-xl flex-col gap-2 text-sm">
        {t("dsh.problemLogId")}
        <input
          value={reportId}
          onChange={(event) => setReportId(event.target.value)}
          placeholder={t("dsh.problemLogPlaceholder")}
          className="rounded border px-3 py-2"
        />
      </label>
      <button type="submit" className="w-fit rounded border px-4 py-2">
        {t("dsh.problemLogDownload")}
      </button>
      {message ? <p role="alert">{message}</p> : null}
    </form>
  );
}
