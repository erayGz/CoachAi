import { useState, type ComponentType } from "react";
import { DashboardScreen } from "../screens/DashboardScreen";
import { FirstTouchScreen } from "../screens/FirstTouchScreen";
import { HistoryScreen } from "../screens/HistoryScreen";
import { LabsScreen } from "../screens/LabsScreen";
import { PassingScreen } from "../screens/PassingScreen";
import { ProcessingScreen } from "../screens/ProcessingScreen";
import { ProfileScreen } from "../screens/ProfileScreen";
import { ResultsScreen } from "../screens/ResultsScreen";
import { ShootingGuideScreen } from "../screens/ShootingGuideScreen";
import { SplashScreen } from "../screens/SplashScreen";
import { TrainingScreen } from "../screens/TrainingScreen";
import { VideoUploadScreen } from "../screens/VideoUploadScreen";
import { initialScreen, screenRegistry } from "../utils/navigation";
import { createAnalysisSessionId } from "../utils/session";
import { saveAnalysisToHistory } from "../utils/historyStorage";
import { applyAnalysisRewards, getGamificationState } from "../utils/gamificationStorage";
import { applyAnalysisSkillRewards } from "../utils/skillTreeStorage";
import { refreshWeeklyTrainingPlanIfNeeded } from "../utils/trainingPlanStorage";
import { G } from "../utils/theme";
import type { AnalysisResult, AnalysisSession, AppScreenProps, PracticePlanId, Screen, VideoValidationResult } from "../types";

const screenComponents: Record<Screen, ComponentType<AppScreenProps>> = {
  splash: SplashScreen,
  dashboard: DashboardScreen,
  labs: LabsScreen,
  training: TrainingScreen,
  "shooting-guide": ShootingGuideScreen,
  passing: PassingScreen,
  "first-touch": FirstTouchScreen,
  "video-upload": VideoUploadScreen,
  processing: ProcessingScreen,
  results: ResultsScreen,
  history: HistoryScreen,
  profile: ProfileScreen,
};

const showDevScreenSwitcher = import.meta.env.DEV && import.meta.env.VITE_SHOW_SCREEN_SWITCHER === "true";

export default function App() {
  const [screen, setScreen] = useState<Screen>(initialScreen);
  const [screenKey, setScreenKey] = useState(0);
  const [selectedVideoValidation, setSelectedVideoValidation] = useState<VideoValidationResult | null>(null);
  const [currentAnalysisSession, setCurrentAnalysisSession] = useState<AnalysisSession | null>(null);
  const [selectedPracticePlan, setSelectedPracticePlan] = useState<PracticePlanId | null>(null);

  const selectedVideo = selectedVideoValidation?.isValid ? selectedVideoValidation.metadata : null;

  function go(nextScreen: Screen, plan: PracticePlanId | null = null) {
    if (nextScreen === "training") setSelectedPracticePlan(plan);
    setScreen(nextScreen);
    setScreenKey((current) => current + 1);
  }

  function handleVideoValidationChange(validation: VideoValidationResult | null) {
    setSelectedVideoValidation(validation);
    setCurrentAnalysisSession(null);
  }

  function clearSelectedVideo() {
    setSelectedVideoValidation(null);
    setCurrentAnalysisSession(null);
  }

  function startAnalysis() {
    if (!selectedVideo) {
      return;
    }

    setCurrentAnalysisSession({
      id: createAnalysisSessionId(),
      selectedVideo,
      status: "processing",
      createdAt: new Date().toISOString(),
      savedToHistory: false,
    });
    go("processing");
  }

  function completeAnalysis(sessionId: string, result: AnalysisResult) {
    setCurrentAnalysisSession((currentSession) => {
      if (!currentSession || currentSession.id !== sessionId || currentSession.status === "completed") {
        return currentSession;
      }

      const completedSession: AnalysisSession = {
        ...currentSession,
        status: "completed",
        completedAt: result.createdAt ?? new Date().toISOString(),
        historyItemId: result.overallScore === null ? undefined : result.id ?? currentSession.id,
        savedToHistory: result.overallScore !== null,
        result,
      };

      if (result.overallScore === null) {
        return completedSession;
      }

      saveAnalysisToHistory(completedSession);
      const rewardSummary = applyAnalysisRewards(result);
      const skillRewardSummary = applyAnalysisSkillRewards(result);
      refreshWeeklyTrainingPlanIfNeeded(skillRewardSummary.skillTreeState, getGamificationState(), result);

      return {
        ...completedSession,
        rewardSummary,
        skillRewardSummary,
      };
    });
  }

  const ActiveScreen = screenComponents[screen];
  const screenProps: AppScreenProps = {
    go,
    selectedPracticePlan,
    onOpenPracticePlan: (id) => go("training", id),
    selectedVideo,
    selectedVideoValidation,
    currentAnalysisSession,
    onVideoValidationChange: handleVideoValidationChange,
    onClearSelectedVideo: clearSelectedVideo,
    onStartAnalysis: startAnalysis,
    onCompleteAnalysis: completeAnalysis,
  };

  return (
    <div className="coachai-app-shell">
      {showDevScreenSwitcher && (
        <div className="coachai-dev-switcher flex flex-wrap gap-1.5 max-w-[420px] justify-center">
          {screenRegistry.map(({ id, label }, index) => (
            <button
              key={id}
              onClick={() => go(id)}
              className="px-3 py-1 rounded-full text-[10px] font-bold tracking-wide transition-all"
              style={{
                background: screen === id ? G.greenDim : "#0C1126",
                color: screen === id ? G.green : G.muted,
                border: `1px solid ${screen === id ? G.greenBorder : "rgba(255,255,255,0.05)"}`,
                fontFamily: "'JetBrains Mono', monospace",
              }}
            >
              {String(index + 1).padStart(2, "0")} {label}
            </button>
          ))}
        </div>
      )}

      <div key={screenKey} className="coachai-screen-surface overflow-hidden" style={{ background: G.bg }}>
        <ActiveScreen {...screenProps} />
      </div>
    </div>
  );
}
