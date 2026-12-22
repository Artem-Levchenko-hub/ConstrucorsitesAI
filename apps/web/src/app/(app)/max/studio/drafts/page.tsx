import { getStudioSession } from "../../getStudioSession";
import { MaxStudio } from "@/components/max/MaxStudio";
import { StudioScope } from "@/components/max/StudioProjectLink";

export default async function StudioDrafts() {
  const session = await getStudioSession();
  if (!session) return null;
  return <StudioScope><MaxStudio email={session.email} ownerKey={session.id} /></StudioScope>;
}
