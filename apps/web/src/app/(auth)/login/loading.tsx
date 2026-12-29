import { AuthCard } from "@/components/auth/AuthCard";

export default function LoginLoading() {
  return (
    <AuthCard title="Вход в Yleum" footer={null}>
      <p role="status" className="text-sm text-fg-secondary">Открываем форму входа…</p>
    </AuthCard>
  );
}
