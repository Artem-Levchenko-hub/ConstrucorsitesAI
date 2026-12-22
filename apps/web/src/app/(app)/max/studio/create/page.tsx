import { StudioScope } from "@/components/max/StudioProjectLink";
import MaxModulesPage from "../../modules/page";

export default function StudioCreate(props: Parameters<typeof MaxModulesPage>[0]) {
  return <StudioScope><MaxModulesPage {...props} /></StudioScope>;
}
