"use client";

import { useParams } from "next/navigation";

import { ArticlePage } from "@/components/kb/article-page";
import { RequirePermission } from "@/components/shell/require-permission";

// The id is checked before any request; the API answers 404 for articles of other
// organisations, and for unpublished ones to readers without kb.manage.
export default function AppArticlePage() {
  const { articleId } = useParams<{ articleId: string }>();
  return (
    <RequirePermission permissions={["kb.read"]}>
      <ArticlePage key={articleId} articleId={articleId} />
    </RequirePermission>
  );
}
