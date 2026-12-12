export type Screen =
  | "splash"
  | "dashboard"
  | "labs"
  | "training"
  | "shooting-guide"
  | "passing"
  | "first-touch"
  | "video-upload"
  | "processing"
  | "results"
  | "history"
  | "profile";

export type Navigate = (screen: Screen) => void;

export type PracticePlanId = "first-shot" | "wing-finishing" | "shooting-support-foot" | "shooting-posture" | "shooting-finish"
  | "first-time-finish" | "finish-under-pressure" | "passing-gate" | "passing-support-foot" | "passing-posture"
  | "pass-into-stride" | "one-touch-passing" | "pass-through-pressure";

export type ScreenProps = {
  go: Navigate;
};

export type StatItem = {
  label: string;
  value: string;
  sub?: string;
  color: string;
};

export type SubScore = {
  label: string;
  score: number;
  color: string;
  delta: string;
  status: "Strong" | "Good" | "Needs Work";
};

export type TrainingDrill = {
  name: string;
  reps: string;
  focus: string;
};

export type AnalysisLevel =
  | "Beginner"
  | "Developing"
  | "Intermediate"
  | "Advanced"
  | "Elite";

export type VideoQuality = "Fair" | "Good" | "Excellent";

export type AnalysisReliability = "Medium" | "Good" | "High";

export type AnalysisConfidence = "Low" | "Medium" | "High";

export type VideoQualityCheckStatus = "pass" | "warning" | "fail";

export type VideoQualityCheck = {
  label: string;
  status: VideoQualityCheckStatus;
  message: string;
};

export type VideoQualityReport = {
  quality: VideoQuality;
  reliability: AnalysisReliability;
  warnings: string[];
  checks: VideoQualityCheck[];
};

export type DrillValidityStatus = "Valid" | "Unclear" | "Invalid";

export type DrillValidityConfidence = "High" | "Medium" | "Low";

export type DrillValidityCheckStatus = "pass" | "warning" | "fail";

export type DrillValidityCheck = {
  label: string;
  status: DrillValidityCheckStatus;
  message: string;
};

export type DrillValidityReport = {
  status: DrillValidityStatus;
  confidence: DrillValidityConfidence;
  warnings: string[];
  checks: DrillValidityCheck[];
};

export type PoseQuality = "Good" | "Partial" | "Poor";

export type PoseFrameSummary = {
  frameIndex: number;
  timestampSeconds: number;
  poseDetected: boolean;
  landmarkCount: number;
  visibilityAverage: number | null;
};

export type PoseAnalysisSummary = {
  framesAnalyzed: number;
  framesWithPose: number;
  poseDetectionRate: number;
  averageVisibility: number | null;
  poseQuality: PoseQuality;
  frameSummaries: PoseFrameSummary[];
};

export type ShootingAnalysisCategory =
  | "Approach & Balance"
  | "Plant Foot Position"
  | "Body Posture"
  | "Contact Mechanics"
  | "Follow-through"
  | "Accuracy";

export type AnalysisMainFocus =
  | ShootingAnalysisCategory
  | "Recording Clarity"
  | "Shot Action Clarity"
  | "No clear weakness";

export type ShotBallFlight = {
  sampleCount: number;
  observedSeconds: number;
  imageDirectionDegrees: number;
  projectedTravelBallDiameters: number;
};

export type PassingTarget = { x: number; y: number; timeSeconds: number };

export type KickReviewFrame = { frameIndex: number; timeSeconds: number; jpegBase64: string | null };
export type KickFrameReview = {
  verification: "verified" | "frame_estimate";
  before: KickReviewFrame | null;
  contact: KickReviewFrame;
  departure: KickReviewFrame | null;
};

export type FirstTouchResult = {
  outcome: "controlled" | "directed" | "redirected" | "got_away" | "unclear";
  receivingFoot: "left" | "right";
  contactTimeSeconds: number;
  stance?: {
    torsoLeanDegrees: number | null;
    receivingKneeBendDegrees: number | null;
    oppositeKneeBendDegrees: number | null;
    feetSpacingTorsoLengths: number | null;
    qualityScore?: number | null;
    feedback?: string | null;
  };
  speedReductionPercent: number;
  ballSeparationTorsoLengths: number | null;
  feedback: string;
  frameReview: KickFrameReview | null;
};

export type EstimatedKick = {
  outcome: "contact_estimated";
  contactTimeSeconds: number;
  contactFrameIndex: number;
  firstDepartureSeconds: number;
  kickingFoot: "left" | "right";
  detail: string;
  frameReview?: KickFrameReview | null;
};

export type PassingResult = {
  outcome: "completed_pass" | "target_reached" | "release_verified";
  kickingFoot: "left" | "right";
  contactTimeSeconds: number;
  departureTimeSeconds: number;
  frameReview?: KickFrameReview | null;
  receptionTimeSeconds?: number;
  secondPlayerDetected: boolean;
  targetMarked: boolean;
  targetArrival: { timeSeconds: number; frameIndex: number } | null;
  actionAssessment?: "ground_pass_like" | "shot_like" | "uncertain" | null;
  techniqueScore: number | null;
  outcomeBonus: number;
  overallScore: number | null;
  technicalBreakdown: { label: string; score: number; feedback: string }[];
  aiCoachFeedback: string;
  recommendedDrill: string | null;
};

export type SupportFootPracticeMeasurement = {
  distanceTorsoLengths: number;
  kickingFoot: "left" | "right";
  videoFingerprint: string;
};

export type ShootingAnalysisResult = {
  id?: string;
  createdAt?: string;
  moduleName?: string;
  drillName?: string;
  overallScore: number;
  level: AnalysisLevel;
  techniqueScore?: number;
  ballOutcomeScore?: number | null;
  ballFlight?: ShotBallFlight | null;
  frameReview?: KickFrameReview | null;
  detectedShots: number | string;
  totalShots?: number;
  videoQuality: VideoQuality;
  analysisReliability: AnalysisReliability;
  analysisConfidence?: AnalysisConfidence;
  mainFocus: AnalysisMainFocus;
  mainFocusDescription: string;
  technicalBreakdown: SubScore[];
  techniqueMetricsTotal?: number | null;
  aiCoachFeedback: string;
  recommendedTraining: TrainingDrill[];
  uploadedFile?: UploadedFileMetadata;
  videoMetadata?: VideoMetadata;
  videoQualityReport?: VideoQualityReport;
  drillValidityReport?: DrillValidityReport | null;
  sampledFrames?: SampledFrameInfo[];
  poseAnalysis?: PoseAnalysisSummary | null;
  supportFootPractice?: SupportFootPracticeMeasurement | null;
};

type ShootingTechniqueResult = Omit<ShootingAnalysisResult, "overallScore" | "level"> & {
  overallScore: null;
  level: null;
  techniqueScore: number | null;
};

export type AnalysisResult = ShootingAnalysisResult | ShootingTechniqueResult;

export type HistoryItem = {
  score: number;
  date: string;
  delta: number | null;
  label: string;
};

export type AnalysisHistoryItem = {
  id: string;
  createdAt: string;
  moduleName: string;
  drillName: string;
  overallScore: number;
  level: AnalysisLevel;
  detectedShots: number | string;
  totalShots?: number;
  videoQuality: VideoQuality;
  analysisReliability: AnalysisReliability;
  analysisConfidence?: AnalysisConfidence;
  mainFocus: string;
  videoMetadata?: VideoMetadata;
  videoQualityReport?: VideoQualityReport;
  drillValidityReport?: DrillValidityReport | null;
  sampledFrames?: SampledFrameInfo[];
  poseAnalysis?: PoseAnalysisSummary | null;
};

export type BadgeId =
  | "first-shot-analysis"
  | "three-analyses-completed"
  | "accuracy-builder"
  | "follow-through-fixer"
  | "clean-video"
  | "consistent-trainer";

export type Badge = {
  id: BadgeId;
  name: string;
  description: string;
};

export type LevelProgress = {
  currentLevel: number;
  currentLevelXp: number;
  nextLevel: number;
  nextLevelXp: number;
  progressPercent: number;
};

export type GamificationState = {
  totalXp: number;
  analysesCompleted: number;
  currentLevel: number;
  currentStreak: number;
  lastAnalysisDate: string | null;
  unlockedBadges: BadgeId[];
  dailyQuestCompletedDate: string | null;
  weeklyQuestProgress: number;
  weeklyQuestAnchorDate: string | null;
  rewardedAnalysisIds: string[];
  analysisDates: string[];
};

export type AnalysisRewardSummary = {
  analysisId: string;
  xpEarned: number;
  totalXp: number;
  previousLevel: number;
  currentLevel: number;
  levelProgress: LevelProgress;
  newlyUnlockedBadges: Badge[];
  dailyQuestCompleted: boolean;
  weeklyQuestProgress: number;
  alreadyRewarded: boolean;
};

export type SkillId =
  | "approach-balance"
  | "plant-foot-position"
  | "body-posture"
  | "contact-mechanics"
  | "follow-through"
  | "accuracy"
  | "recording-clarity"
  | "shot-action-clarity";

export type SkillStatus = "locked" | "active" | "developing" | "strong";

export type SkillNode = {
  id: SkillId;
  name: AnalysisMainFocus;
  description: string;
  xp: number;
  level: number;
  progressPercent: number;
  status: SkillStatus;
};

export type SkillTreeState = {
  skills: SkillNode[];
  lastUpdatedAt: string | null;
  recommendedFocusSkillId: SkillId | null;
  rewardedSkillAnalysisIds: string[];
};

export type SkillRewardSummary = {
  skillId: SkillId;
  skillName: string;
  xpEarned: number;
  previousLevel: number;
  newLevel: number;
  leveledUp: boolean;
};

export type SkillTreeRewardResult = {
  analysisId: string;
  rewards: SkillRewardSummary[];
  skillTreeState: SkillTreeState;
  recommendedFocusSkillId: SkillId | null;
  alreadyRewarded: boolean;
};

export type WeeklyTrainingTaskStatus = "todo" | "done";

export type WeeklyTrainingTaskCategory = "recording" | "technical" | "analysis" | "recovery";

export type WeeklyTrainingTask = {
  id: string;
  title: string;
  description: string;
  status: WeeklyTrainingTaskStatus;
  category: WeeklyTrainingTaskCategory;
  xpReward?: number;
};

export type WeeklyTrainingPlan = {
  id: string;
  weekStartDate: string;
  focusSkillId: SkillId;
  focusSkillName: string;
  focusReason: string;
  tasks: WeeklyTrainingTask[];
  createdAt: string;
  updatedAt: string;
};

export type ProfileField = {
  label: string;
  value: string;
};

export type VideoRule = {
  icon: string;
  title: string;
  detail: string;
};

export type SelectedVideoMetadata = {
  fileName: string;
  fileSizeMb: number;
  durationSeconds: number;
  file: File;
};

export type UploadedFileMetadata = {
  filename: string;
  contentType: string;
  fileSizeBytes: number;
};

export type VideoMetadata = {
  durationSeconds: number;
  fps: number;
  width: number;
  height: number;
  frameCount: number;
  sampledFrameCount: number;
};

export type SampledFrameInfo = {
  frameIndex: number;
  timestampSeconds: number;
  width: number;
  height: number;
};

export type AnalysisSessionStatus = "processing" | "completed";

export type AnalysisSession = {
  id: string;
  selectedVideo: SelectedVideoMetadata;
  status: AnalysisSessionStatus;
  createdAt: string;
  completedAt?: string;
  historyItemId?: string;
  savedToHistory: boolean;
  result?: AnalysisResult;
  rewardSummary?: AnalysisRewardSummary;
  skillRewardSummary?: SkillTreeRewardResult;
};

export type VideoValidationError =
  | "not-video"
  | "duration-unavailable"
  | "too-short"
  | "too-long";

export type VideoValidationResult =
  | {
      isValid: true;
      metadata: SelectedVideoMetadata;
      error: null;
      message: null;
    }
  | {
      isValid: false;
      metadata: SelectedVideoMetadata | null;
      error: VideoValidationError;
      message: string;
    };

export type AppScreenProps = ScreenProps & {
  selectedPracticePlan: PracticePlanId | null;
  onOpenPracticePlan: (id: PracticePlanId) => void;
  selectedVideo: SelectedVideoMetadata | null;
  selectedVideoValidation: VideoValidationResult | null;
  currentAnalysisSession: AnalysisSession | null;
  onVideoValidationChange: (validation: VideoValidationResult | null) => void;
  onClearSelectedVideo: () => void;
  onStartAnalysis: () => void;
  onCompleteAnalysis: (sessionId: string, result: AnalysisResult) => void;
};
