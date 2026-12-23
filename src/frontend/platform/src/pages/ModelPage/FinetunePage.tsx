import { Segmented } from "@bisheng/ui";
import { useTranslation } from "react-i18next";
import { useNavigate, useSearchParams } from "react-router-dom";
import DataSetPage from "@/pages/DataSetPage";
import { Finetune } from "./finetune";

/** Training tasks and the datasets they use share one page and the model menu permission (F017 AC-78). */
export default function FinetunePage() {
  const { t } = useTranslation("model");
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const view = params.get("view") === "dataset" ? "dataset" : "task";
  const leading = (
    <Segmented
      aria-label={t("model.modelFineTune", { ns: "bs" })}
      value={view}
      onChange={(key) => navigate(key === "dataset" ? "/model/finetune?view=dataset" : "/model/finetune")}
      options={[
        { value: "task", label: t("finetune.trainingTasks") },
        { value: "dataset", label: t("menu.dataset", { ns: "bs" }) },
      ]}
    />
  );
  return view === "dataset" ? <DataSetPage leading={leading} /> : <Finetune leading={leading} />;
}
