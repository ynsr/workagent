import * as React from "react"
import {
  Activity,
  AlarmClock,
  Archive,
  ArrowLeft,
  Badge,
  Ban,
  Bell,
  Book,
  BookOpen,
  Box,
  Bug,
  Calendar,
  ChartNetwork,
  Chat,
  ChatMessages,
  Check,
  CheckCircle,
  CheckCircleOne,
  CheckHexagon,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  ChevronsLeft,
  ChevronsRight,
  ChevronsUpDown,
  Circle,
  Clipboard,
  Clock3,
  CodeSquare,
  Cog,
  Command,
  Compass,
  Config,
  Copy,
  DangerCircle,
  DangerTriangle,
  Database,
  Diamond,
  Download,
  EditOne,
  ExternalLink,
  Eye,
  FileCheck,
  FilePlus,
  FileText,
  Flag,
  FlaskConical,
  Folder,
  FolderKanban,
  FolderOne,
  FunnyGhost,
  Gift,
  GitBranch,
  GitCommit,
  GitDiff,
  GitMerge,
  GitPullRequest,
  Globe,
  GripVertical,
  Image,
  Inbox,
  Info,
  Kanban,
  Key,
  Lamp,
  LayersTwo,
  LayoutDashboard,
  Lightning,
  Like,
  Link,
  LinkOne,
  ListCheck,
  Lock,
  Microchip,
  Monitor,
  Moon,
  Package,
  PanelRightClose,
  PanelRightOpen,
  Pause,
  Pencil,
  Play,
  Plus,
  QuestionCircle,
  Redo,
  Refresh,
  Repeat,
  Rewind,
  Ribbon,
  Rocket,
  Search,
  SearchX,
  Send,
  Shield,
  ShieldCheck,
  ShieldCrossed,
  ShieldOne,
  Smile,
  Sparkles,
  Spinner,
  SpinnerOne,
  Square,
  Star,
  Sun,
  Table,
  Tag,
  Target,
  Terminal,
  Ticket,
  Tool,
  Trash,
  Undo,
  Unlink,
  UserPlus,
  Wrench,
  X,
  XCircle,
  Zap,
  type MynaIconsProps,
} from "@mynaui/icons-react"
import { cn } from "@/lib/utils"

export type IconSize = "xs" | "sm" | "default" | "lg"

const SIZE_CLASSES: Record<IconSize, string> = {
  xs: "size-3",
  sm: "size-3.5",
  default: "size-4",
  lg: "size-5",
}

export interface IconProps extends Omit<MynaIconsProps, "size" | "stroke"> {
  className?: string
  size?: IconSize
  strokeWidth?: number
  "aria-label"?: string
  "aria-hidden"?: boolean | "true" | "false"
}

export type IconComponent = React.ComponentType<IconProps>

function hasExplicitSize(className?: string): boolean {
  if (!className) return false
  return /\b(?:size|h|w)-/.test(className)
}

export function wrapIcon(
  Component: React.ComponentType<MynaIconsProps>,
  displayName: string,
): IconComponent {
  const Wrapped = ({
    className,
    size = "default",
    strokeWidth = 1.5,
    "aria-label": ariaLabel,
    "aria-hidden": ariaHidden,
    ...rest
  }: IconProps) => {
    const resolvedHidden = ariaLabel ? ariaHidden : (ariaHidden ?? true)
    return (
      <Component
        {...rest}
        data-icon={displayName}
        stroke={strokeWidth}
        aria-label={ariaLabel}
        aria-hidden={resolvedHidden}
        className={cn(
          "shrink-0",
          !hasExplicitSize(className) && SIZE_CLASSES[size],
          className,
        )}
      />
    )
  }
  Wrapped.displayName = displayName
  return Wrapped
}

function CustomBotSvg(props: MynaIconsProps) {
  const { stroke = 1.5, ...rest } = props
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={stroke}
      strokeLinecap="round"
      strokeLinejoin="round"
      {...rest}
    >
      <path d="M12 8V4H8" />
      <rect width="16" height="12" x="4" y="8" rx="2" />
      <path d="M2 14h2" />
      <path d="M20 14h2" />
      <path d="M15 13v2" />
      <path d="M9 13v2" />
    </svg>
  )
}

function CustomStethoscopeSvg(props: MynaIconsProps) {
  const { stroke = 1.5, ...rest } = props
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={stroke}
      strokeLinecap="round"
      strokeLinejoin="round"
      {...rest}
    >
      <path d="M11 2v2" />
      <path d="M5 2v2" />
      <path d="M5 3H4a2 2 0 0 0-2 2v4a6 6 0 0 0 12 0V5a2 2 0 0 0-2-2h-1" />
      <path d="M8 15a6 6 0 0 0 12 0v-3" />
      <circle cx="20" cy="10" r="2" />
    </svg>
  )
}

// Wrapped UI & Domain Icons
export const ActivityIcon = wrapIcon(Activity, "Activity")
export const AlarmClockIcon = wrapIcon(AlarmClock, "AlarmClock")
export const AlertCircle = wrapIcon(DangerCircle, "AlertCircle")
export const AlertTriangle = wrapIcon(DangerTriangle, "AlertTriangle")
export const ArchiveIcon = wrapIcon(Archive, "Archive")
export const ArrowLeftIcon = wrapIcon(ArrowLeft, "ArrowLeft")
export const Award = wrapIcon(Ribbon, "Award")
export const BadgeCheck = wrapIcon(CheckHexagon, "BadgeCheck")
export const BadgeIcon = wrapIcon(Badge, "Badge")
export const BanIcon = wrapIcon(Ban, "Ban")
export const BellIcon = wrapIcon(Bell, "Bell")
export const BookOpenIcon = wrapIcon(BookOpen, "BookOpen")
export const Bot = wrapIcon(CustomBotSvg, "Bot")
export const Boxes = wrapIcon(Package, "Boxes")
export const Braces = wrapIcon(CodeSquare, "Braces")
export const Brain = wrapIcon(Lightning, "Brain")
export const BugIcon = wrapIcon(Bug, "Bug")
export const CalendarClock = wrapIcon(Calendar, "CalendarClock")
export const CalendarIcon = wrapIcon(Calendar, "Calendar")
export const CheckIconWrap = wrapIcon(Check, "Check")
export const CheckCheck = wrapIcon(CheckCircleOne, "CheckCheck")
export const CheckCircle2 = wrapIcon(CheckCircle, "CheckCircle2")
export const ChevronDownIconWrap = wrapIcon(ChevronDown, "ChevronDown")
export const ChevronRightIconWrap = wrapIcon(ChevronRight, "ChevronRight")
export const ChevronUpIconWrap = wrapIcon(ChevronUp, "ChevronUp")
export const ChevronsLeftIconWrap = wrapIcon(ChevronsLeft, "ChevronsLeft")
export const ChevronsRightIconWrap = wrapIcon(ChevronsRight, "ChevronsRight")
export const ChevronsUpDownIconWrap = wrapIcon(ChevronsUpDown, "ChevronsUpDown")
export const CircleIconWrap = wrapIcon(Circle, "Circle")
export const CircleAlert = wrapIcon(DangerCircle, "CircleAlert")
export const CircleCheck = wrapIcon(CheckCircle, "CircleCheck")
export const CircleHelp = wrapIcon(QuestionCircle, "CircleHelp")
export const ClipboardCheck = wrapIcon(Clipboard, "ClipboardCheck")
export const ClipboardList = wrapIcon(Clipboard, "ClipboardList")
export const Clock = wrapIcon(Clock3, "Clock")
export const CommandIconWrap = wrapIcon(Command, "Command")
export const CompassIconWrap = wrapIcon(Compass, "Compass")
export const CopyIconWrap = wrapIcon(Copy, "Copy")
export const Cpu = wrapIcon(Microchip, "Cpu")
export const DatabaseIconWrap = wrapIcon(Database, "Database")
export const Diff = wrapIcon(GitDiff, "Diff")
export const DownloadIconWrap = wrapIcon(Download, "Download")
export const Edit2 = wrapIcon(EditOne, "Edit2")
export const ExternalLinkIconWrap = wrapIcon(ExternalLink, "ExternalLink")
export const EyeIconWrap = wrapIcon(Eye, "Eye")
export const FileCheckIconWrap = wrapIcon(FileCheck, "FileCheck")
export const FileCode2 = wrapIcon(CodeSquare, "FileCode2")
export const FilePlusIconWrap = wrapIcon(FilePlus, "FilePlus")
export const FileSearch = wrapIcon(FileText, "FileSearch")
export const FileTextIconWrap = wrapIcon(FileText, "FileText")
export const Files = wrapIcon(Folder, "Files")
export const FlagIconWrap = wrapIcon(Flag, "Flag")
export const FlaskConicalIconWrap = wrapIcon(FlaskConical, "FlaskConical")
export const FolderIconWrap = wrapIcon(Folder, "Folder")
export const FolderGit2 = wrapIcon(FolderKanban, "FolderGit2")
export const FolderOpen = wrapIcon(FolderOne, "FolderOpen")
export const Gauge = wrapIcon(Activity, "Gauge")
export const Gem = wrapIcon(Diamond, "Gem")
export const Ghost = wrapIcon(FunnyGhost, "Ghost")
export const GiftIconWrap = wrapIcon(Gift, "Gift")
export const GitBranchIconWrap = wrapIcon(GitBranch, "GitBranch")
export const GitMergeIconWrap = wrapIcon(GitMerge, "GitMerge")
export const GitPullRequestIconWrap = wrapIcon(GitPullRequest, "GitPullRequest")
export const GlobeIconWrap = wrapIcon(Globe, "Globe")
export const GripVerticalIconWrap = wrapIcon(GripVertical, "GripVertical")
export const Hammer = wrapIcon(Tool, "Hammer")
export const History = wrapIcon(Rewind, "History")
export const ImageIconWrap = wrapIcon(Image, "Image")
export const InboxIconWrap = wrapIcon(Inbox, "Inbox")
export const InfoIconWrap = wrapIcon(Info, "Info")
export const KanbanIconWrap = wrapIcon(Kanban, "Kanban")
export const KeyRound = wrapIcon(Key, "KeyRound")
export const Layers = wrapIcon(LayersTwo, "Layers")
export const LayoutDashboardIconWrap = wrapIcon(LayoutDashboard, "LayoutDashboard")
export const Library = wrapIcon(Book, "Library")
export const Lightbulb = wrapIcon(Lamp, "Lightbulb")
export const LinkIconWrap = wrapIcon(Link, "Link")
export const Link2 = wrapIcon(LinkOne, "Link2")
export const ListChecks = wrapIcon(ListCheck, "ListChecks")
export const Loader2 = wrapIcon(Spinner, "Loader2")
export const LoaderCircle = wrapIcon(SpinnerOne, "LoaderCircle")
export const LockIconWrap = wrapIcon(Lock, "Lock")
export const MessageSquare = wrapIcon(Chat, "MessageSquare")
export const MessagesSquare = wrapIcon(ChatMessages, "MessagesSquare")
export const MonitorIconWrap = wrapIcon(Monitor, "Monitor")
export const MoonIconWrap = wrapIcon(Moon, "Moon")
export const Network = wrapIcon(ChartNetwork, "Network")
export const PackageIconWrap = wrapIcon(Package, "Package")
export const Palette = wrapIcon(Sparkles, "Palette")
export const PanelRightCloseIconWrap = wrapIcon(PanelRightClose, "PanelRightClose")
export const PanelRightOpenIconWrap = wrapIcon(PanelRightOpen, "PanelRightOpen")
export const PauseIconWrap = wrapIcon(Pause, "Pause")
export const PenLine = wrapIcon(EditOne, "PenLine")
export const PencilIconWrap = wrapIcon(Pencil, "Pencil")
export const PlayIconWrap = wrapIcon(Play, "Play")
export const PlusIconWrap = wrapIcon(Plus, "Plus")
export const Radar = wrapIcon(Target, "Radar")
export const RedoIconWrap = wrapIcon(Redo, "Redo")
export const RefreshCw = wrapIcon(Refresh, "RefreshCw")
export const RepeatIconWrap = wrapIcon(Repeat, "Repeat")
export const RocketIconWrap = wrapIcon(Rocket, "Rocket")
export const RotateCcw = wrapIcon(Undo, "RotateCcw")
export const ScrollText = wrapIcon(FileText, "ScrollText")
export const SearchIconWrap = wrapIcon(Search, "Search")
export const SearchXIconWrap = wrapIcon(SearchX, "SearchX")
export const SendIconWrap = wrapIcon(Send, "Send")
export const Settings = wrapIcon(Cog, "Settings")
export const Settings2 = wrapIcon(Config, "Settings2")
export const ShieldAlert = wrapIcon(ShieldOne, "ShieldAlert")
export const ShieldCheckIconWrap = wrapIcon(ShieldCheck, "ShieldCheck")
export const ShieldIconWrap = wrapIcon(Shield, "Shield")
export const SlidersHorizontal = wrapIcon(Config, "SlidersHorizontal")
export const SmileIconWrap = wrapIcon(Smile, "Smile")
export const SparklesIconWrap = wrapIcon(Sparkles, "Sparkles")
export const Split = wrapIcon(GitBranch, "Split")
export const SquareIconWrap = wrapIcon(Square, "Square")
export const SquareTerminal = wrapIcon(Terminal, "SquareTerminal")
export const StarIconWrap = wrapIcon(Star, "Star")
export const Stethoscope = wrapIcon(CustomStethoscopeSvg, "Stethoscope")
export const SunIconWrap = wrapIcon(Sun, "Sun")
export const Swords = wrapIcon(ShieldCrossed, "Swords")
export const Table2 = wrapIcon(Table, "Table2")
export const TagIconWrap = wrapIcon(Tag, "Tag")
export const Tags = wrapIcon(Tag, "Tags")
export const TargetIconWrap = wrapIcon(Target, "Target")
export const TerminalIconWrap = wrapIcon(Terminal, "Terminal")
export const TestTube = wrapIcon(FlaskConical, "TestTube")
export const TestTubes = wrapIcon(FlaskConical, "TestTubes")
export const ThumbsUp = wrapIcon(Like, "ThumbsUp")
export const TicketIconWrap = wrapIcon(Ticket, "Ticket")
export const Timer = wrapIcon(AlarmClock, "Timer")
export const Trash2 = wrapIcon(Trash, "Trash2")
export const TriangleAlert = wrapIcon(DangerTriangle, "TriangleAlert")
export const Trophy = wrapIcon(Ribbon, "Trophy")
export const Undo2 = wrapIcon(Undo, "Undo2")
export const UnlinkIconWrap = wrapIcon(Unlink, "Unlink")
export const UserPlusIconWrap = wrapIcon(UserPlus, "UserPlus")
export const WandSparkles = wrapIcon(Sparkles, "WandSparkles")
export const Workflow = wrapIcon(GitCommit, "Workflow")
export const WrenchIconWrap = wrapIcon(Wrench, "Wrench")
export const XCircleIconWrap = wrapIcon(XCircle, "XCircle")
export const XIconWrap = wrapIcon(X, "X")
export const ZapIconWrap = wrapIcon(Zap, "Zap")

// Public standard icon names matching existing imports
export {
  ActivityIcon as Activity,
  ArchiveIcon as Archive,
  ArrowLeftIcon as ArrowLeft,
  BanIcon as Ban,
  BellIcon as Bell,
  BookOpenIcon as BookOpen,
  Box as BoxRaw,
  BugIcon as Bug,
  CalendarIcon as Calendar,
  CheckIconWrap as Check,
  CheckIconWrap as CheckIcon,
  ChevronDownIconWrap as ChevronDown,
  ChevronDownIconWrap as ChevronDownIcon,
  ChevronRightIconWrap as ChevronRight,
  ChevronUpIconWrap as ChevronUp,
  ChevronUpIconWrap as ChevronUpIcon,
  ChevronsLeftIconWrap as ChevronsLeft,
  ChevronsRightIconWrap as ChevronsRight,
  ChevronsUpDownIconWrap as ChevronsUpDown,
  CircleIconWrap as Circle,
  CommandIconWrap as Command,
  CompassIconWrap as Compass,
  CopyIconWrap as Copy,
  DatabaseIconWrap as Database,
  DownloadIconWrap as Download,
  ExternalLinkIconWrap as ExternalLink,
  EyeIconWrap as Eye,
  FileCheckIconWrap as FileCheck,
  FilePlusIconWrap as FilePlus,
  FileTextIconWrap as FileText,
  FlagIconWrap as Flag,
  FlaskConicalIconWrap as FlaskConical,
  FolderIconWrap as Folder,
  GiftIconWrap as Gift,
  GitBranchIconWrap as GitBranch,
  GitMergeIconWrap as GitMerge,
  GitPullRequestIconWrap as GitPullRequest,
  GlobeIconWrap as Globe,
  GripVerticalIconWrap as GripVertical,
  ImageIconWrap as Image,
  InboxIconWrap as Inbox,
  InfoIconWrap as Info,
  KanbanIconWrap as Kanban,
  LayoutDashboardIconWrap as LayoutDashboard,
  LinkIconWrap as Link,
  LockIconWrap as Lock,
  MonitorIconWrap as Monitor,
  MoonIconWrap as Moon,
  PackageIconWrap as Package,
  PanelRightCloseIconWrap as PanelRightClose,
  PanelRightOpenIconWrap as PanelRightOpen,
  PauseIconWrap as Pause,
  PencilIconWrap as Pencil,
  PlayIconWrap as Play,
  PlusIconWrap as Plus,
  RedoIconWrap as Redo,
  RepeatIconWrap as Repeat,
  RocketIconWrap as Rocket,
  SearchIconWrap as Search,
  SearchXIconWrap as SearchX,
  SendIconWrap as Send,
  ShieldIconWrap as Shield,
  ShieldCheckIconWrap as ShieldCheck,
  SmileIconWrap as Smile,
  SparklesIconWrap as Sparkles,
  SquareIconWrap as Square,
  StarIconWrap as Star,
  SunIconWrap as Sun,
  TagIconWrap as Tag,
  TargetIconWrap as Target,
  TerminalIconWrap as Terminal,
  TicketIconWrap as Ticket,
  UnlinkIconWrap as Unlink,
  UserPlusIconWrap as UserPlus,
  WrenchIconWrap as Wrench,
  XCircleIconWrap as XCircle,
  XIconWrap as X,
  ZapIconWrap as Zap,
}

/** Registry of all curated ACTION_ICONS and UI icon names for ActionIcon / IconPicker. */
export const ACTION_ICON_REGISTRY: Record<string, IconComponent> = {
  Zap: ZapIconWrap,
  Sparkles: SparklesIconWrap,
  WandSparkles,
  Star: StarIconWrap,
  Gem,
  Lightbulb,
  Bot,
  Brain,
  FileText: FileTextIconWrap,
  Files,
  FilePlus: FilePlusIconWrap,
  FileSearch,
  ScrollText,
  ClipboardList,
  ClipboardCheck,
  BookOpen: BookOpenIcon,
  GitBranch: GitBranchIconWrap,
  GitPullRequest: GitPullRequestIconWrap,
  GitMerge: GitMergeIconWrap,
  Split,
  Diff,
  History,
  Repeat: RepeatIconWrap,
  TestTube,
  TestTubes,
  FlaskConical: FlaskConicalIconWrap,
  CheckCheck,
  ListChecks,
  ShieldCheck: ShieldCheckIconWrap,
  CircleCheck,
  BadgeCheck,
  Rocket: RocketIconWrap,
  Play: PlayIconWrap,
  Send: SendIconWrap,
  Terminal: TerminalIconWrap,
  Command: CommandIconWrap,
  Settings,
  SlidersHorizontal,
  Wrench: WrenchIconWrap,
  Hammer,
  Search: SearchIconWrap,
  Eye: EyeIconWrap,
  Radar,
  Compass: CompassIconWrap,
  Target: TargetIconWrap,
  Flag: FlagIconWrap,
  Tag: TagIconWrap,
  Gauge,
  Timer,
  Activity: ActivityIcon,
  MessageSquare,
  ThumbsUp,
  Award,
  Trophy,
  Package: PackageIconWrap,
  Boxes,
  Layers,
  Workflow,
  Network,
  PenLine,
  Bug: BugIcon,
  Shield: ShieldIconWrap,
  Swords,
  KeyRound,
  Lock: LockIconWrap,
  Database: DatabaseIconWrap,
  Globe: GlobeIconWrap,
  Braces,
  Calendar: CalendarIcon,
  Clock,
  Bell: BellIcon,
  Inbox: InboxIconWrap,
  Archive: ArchiveIcon,
  Folder: FolderIconWrap,
  Kanban: KanbanIconWrap,
  Copy: CopyIconWrap,
  Link: LinkIconWrap,
  Palette,
  Image: ImageIconWrap,
  Cpu,
  Gift: GiftIconWrap,
  Smile: SmileIconWrap,
  Ghost,
}

const LOWERCASE_ICON_REGISTRY: Record<string, IconComponent> = Object.fromEntries(
  Object.entries(ACTION_ICON_REGISTRY).map(([k, v]) => [k.toLowerCase(), v]),
)

export function resolveActionIcon(name?: string | null): IconComponent {
  const key = (name ?? "").trim()
  if (!key) return ZapIconWrap
  return ACTION_ICON_REGISTRY[key] ?? LOWERCASE_ICON_REGISTRY[key.toLowerCase()] ?? ZapIconWrap
}
