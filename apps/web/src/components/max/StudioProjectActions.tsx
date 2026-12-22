"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { DeleteProjectDialog } from "@/components/projects/DeleteProjectDialog";
import { Button } from "@/components/ui/button";
import type { Project } from "@/lib/api/types";
import Link from "./StudioProjectLink";

export function StudioProjectActions({ project }: { project: Project }) {
  const [open, setOpen] = useState(false);
  const router = useRouter();
  return <main className="mx-auto flex max-w-xl flex-col gap-6 p-6">
    <Link href="/max">← Мои приложения</Link>
    <h1 className="text-2xl font-semibold break-words">{project.name}</h1>
    <Button asChild><Link href={"/max/" + project.id}>Редактировать</Link></Button>
    <Button variant="outline" onClick={() => setOpen(true)}>Удалить проект</Button>
    <DeleteProjectDialog project={project} open={open} onOpenChange={setOpen} maxStudio
      onAccepted={() => router.replace("/max/studio")} />
  </main>;
}
