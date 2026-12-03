import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Field Inspection Assistant",
  description: "Multimodal visual grounding: image + voice in, streaming analysis and bounding boxes out.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="flex min-h-full flex-col bg-slate-950 text-slate-100">{children}</body>
    </html>
  );
}
