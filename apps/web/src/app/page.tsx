import { redirect } from "next/navigation";
import { accessToken } from "@/lib/supabase/server";
import { AccessUnavailable } from "@/components/session-controls";
import { syntheticPreviewEnabled } from "@/lib/synthetic-preview";
export const dynamic = "force-dynamic";
export default async function Home() {
  if (syntheticPreviewEnabled()) redirect("/overview");
  let token: string | null;
  try { token = await accessToken(); } catch { return <AccessUnavailable />; }
  redirect(token ? "/overview" : "/login");
}
