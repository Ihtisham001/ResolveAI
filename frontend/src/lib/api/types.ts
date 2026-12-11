/**
 * Readable names for the generated API types (./schema.d.ts, from the backend's OpenAPI document).
 * Regenerate after a backend API change with `infra/scripts/export-openapi.sh` (repo root).
 */

import type { components, paths } from "./schema";

export type { components, paths };

export type Schemas = components["schemas"];

// Auth (P2-T3, P2-T5): the endpoints the session layer and auth pages use.
export type LoginRequest = Schemas["LoginRequest"];
export type OrganizationSignupRequest = Schemas["OrganizationSignupRequest"];
export type CustomerRegistrationRequest = Schemas["CustomerRegistrationRequest"];
export type InvitationAccept = Schemas["InvitationAccept"];
export type TokenResponse = Schemas["TokenResponse"];
export type MeResponse = Schemas["MeResponse"];

// Customer portal (P3-T3 to P3-T6).
export type CustomerStatus = Schemas["CustomerTicketSummary"]["status"];
export type CustomerTicketSummary = Schemas["CustomerTicketSummary"];
export type CustomerTicket = Schemas["CustomerTicket"];
export type CustomerMessage = Schemas["CustomerMessage"];
export type AttachmentOut = Schemas["AttachmentOut"];
export type CategoryRef = Schemas["CategoryRef"];
export type FeedbackCreate = Schemas["FeedbackCreate"];
export type FeedbackOut = Schemas["FeedbackOut"];
export type CustomerTicketPage = Schemas["Page_CustomerTicketSummary_"];
export type CustomerMessagePage = Schemas["Page_CustomerMessage_"];
export type CustomerSort = NonNullable<
  NonNullable<paths["/api/v1/portal/tickets"]["get"]["parameters"]["query"]>["sort"]
>;

// Staff app (P4-T1 agent inbox).
export type StaffTicketSummary = Schemas["StaffTicketSummary"];
export type TicketSla = Schemas["TicketSlaOut"];
export type SlaTarget = Schemas["SlaTargetOut"];
export type SlaPolicy = Schemas["SlaPolicyOut"];
export type SlaPolicyCreate = Schemas["SlaPolicyCreate"];
export type SlaPolicyUpdate = Schemas["SlaPolicyUpdate"];
// Workload and auto-assignment (P9-T3).
export type WorkloadRow = Schemas["WorkloadRow"];
export type AgentProfileUpdate = Schemas["AgentProfileUpdate"];
export type AssignmentSettings = Schemas["AssignmentSettings"];
// Insights (P10-T3).
export type Insight = Schemas["InsightOut"];
export type InsightDetail = Schemas["InsightDetailOut"];
export type InsightStatus = Insight["status"];
export type InsightRun = Schemas["InsightRunOut"];
export type StaffTicketPage = Schemas["Page_StaffTicketSummary_"];
export type TicketStatus = StaffTicketSummary["status"];
export type TicketPriority = StaffTicketSummary["priority"];
export type StaffSort = NonNullable<
  NonNullable<paths["/api/v1/tickets"]["get"]["parameters"]["query"]>["sort"]
>;
export type CategoryOut = Schemas["CategoryOut"];
export type UserOut = Schemas["UserOut"];
export type UserPage = Schemas["Page_UserOut_"];

// Admin settings (P4-T6): team, invitations and categories.
export type StaffRole = NonNullable<Schemas["UserUpdate"]["role"]>;
export type UserStatus = UserOut["status"];
export type UserUpdate = Schemas["UserUpdate"];
export type RoleOut = Schemas["RoleOut"];
export type InvitationOut = Schemas["InvitationOut"];
export type InvitationStatus = InvitationOut["status"];
export type InvitationCreated = Schemas["InvitationCreated"];
export type InvitationPage = Schemas["Page_InvitationOut_"];
export type CategoryCreate = Schemas["CategoryCreate"];
export type CategoryUpdate = Schemas["CategoryUpdate"];

// Staff app (P4-T2 ticket workspace).
export type StaffTicket = Schemas["StaffTicket"];
export type StaffStatusTarget = StaffTicket["next_statuses"][number];
export type StaffMessage = Schemas["StaffMessage"];
export type StaffMessagePage = Schemas["Page_StaffMessage_"];
export type TicketEvent = Schemas["TicketEventOut"];
export type TicketEventPage = Schemas["Page_TicketEventOut_"];

// Staff app (P4-T3b customer profile panel, FR-2.12).
export type CustomerProfile = Schemas["CustomerProfile"];
export type CustomerCsat = Schemas["Csat"];

// Staff app (P4-T4 in-app notifications, FR-2.13).
export type NotificationOut = Schemas["NotificationOut"];
export type NotificationType = NotificationOut["type"];
export type NotificationPage = Schemas["Page_NotificationOut_"];
export type UnreadCount = Schemas["UnreadCount"];

// Staff app (P5-T8 AI triage panel and AI settings).
export type TicketAiAnalyses = Schemas["TicketAiAnalyses"];
export type AiAnalysis = Schemas["AiAnalysis"];
export type CategorySuggestion = Schemas["CategorySuggestion"];
export type SentimentResult = Schemas["SentimentResult"];
export type RerunQueued = Schemas["RerunQueued"];
export type AiSettings = Schemas["AiSettings"];
export type AiSettingsUpdate = Schemas["AiSettingsUpdate"];
// P7-T5 reply assistant
export type ReplySuggestion = Schemas["ReplySuggestion"];
export type SuggestionSource = Schemas["SuggestionSource"];
// P7-T1 knowledge base
export type KbArticle = Schemas["Article"];
export type KbArticleSummary = Schemas["ArticleSummary"];
export type KbArticleStatus = KbArticle["status"];
export type KbArticleCounts = Schemas["ArticleCounts"];
export type KbArticlePage = { items: KbArticleSummary[]; next_cursor: string | null };
export type KbIndexStatus = KbArticle["index_status"];
export type KbSearchResults = Schemas["SearchResults"];
export type KbSearchHit = Schemas["SearchHit"];
export type KbSuggestions = Schemas["KbSuggestions"];
// P6-T4 priority recommendation
export type PriorityRecommendation = Schemas["PriorityRecommendation"];
export type PriorityReason = Schemas["PriorityReason"];
// P6-T3 similar tickets and links
export type SimilarTickets = Schemas["SimilarTickets"];
export type SimilarTicket = Schemas["SimilarTicket"];
export type LinkedTicket = Schemas["LinkedTicket"];
export type TicketLinks = Schemas["TicketLinks"];
export type TicketLink = Schemas["TicketLinkOut"];
export type LinkType = TicketLink["link_type"];

// Analytics (P8-T2).
export type AnalyticsSummary = Schemas["SummaryOut"];
export type AnalyticsMetrics = Schemas["SummaryMetrics"];
export type AnalyticsTrend = Schemas["TrendOut"];
export type AnalyticsDistribution = Schemas["DistributionOut"];
export type AnalyticsAgents = Schemas["AgentsOut"];
export type AnalyticsAgentRow = Schemas["AgentRowOut"];
export type AnalyticsDuration = Schemas["DurationOut"];
export type AnalyticsRate = Schemas["RateOut"];

// Historical import (P11-T4).
export type ImportField = Schemas["ImportFieldOut"];
export type ImportJob = Schemas["ImportJobOut"];
export type ImportJobDetail = Schemas["ImportJobDetailOut"];
export type ImportStatus = ImportJob["status"];
export type ImportCounts = Schemas["ImportCounts"];
export type ImportOptions = Schemas["ImportOptions"];
export type ImportMappingIn = Schemas["ImportMappingIn"];
export type ImportRowIssue = Schemas["ImportRowIssueOut"];
export type ImportIssueKind = ImportRowIssue["kind"];
