// "/" has no page of its own: go to the chat (AppShell sends signed-out visitors on to /login).
import { redirect } from "next/navigation";

export default function Home() {
  redirect("/chat");
}
