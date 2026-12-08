import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";

export type Lang = "ne" | "en";
type Params = Record<string, string | number>;

const en = {
  beta: "Beta",
  switchTo: "नेपाली",
  switchLabel: "नेपालीमा हेर्नुहोस्",
  eyebrow: "A LITTLE VOICE. A WHOLE NEW VERSION.",
  h1a: "Your favorite song.",
  h1b: "Your voice.",
  intro: "Pick a track, sing a few lines, and hear the whole song sung back in your voice.",
  step1: "Pick your track",
  loadingSongs: "Loading songs…",
  step2: "Add your voice",
  consent: "This is my own voice, and I'm using it to make a cover for myself.",
  submit: "Create my cover",
  submitting: "Uploading…",
  inProgress: "Your cover is in progress",
  uploadingMsg: "Uploading your recording…",
  queuedMsg: "Your cover is on its way. It usually takes a few minutes.",
  footnote: "No account needed. Your recording is deleted as soon as your cover is made, and covers are deleted after {days} days.",
  deleteConfirm: "Delete your cover of “{title}”? This can't be undone.",
  deleteFailed: "Couldn't delete that cover.",
  historyTitle: "Your covers",
  refresh: "Refresh",
  historyEmpty: "Covers you make in this browser show up here.",
  footer: "Covers are made with AI for personal fun. Please don't present them as the original artist's work.",
  unavailable: "The studio is unavailable right now.",
  "status.queued": "queued",
  "status.dispatched": "starting",
  "status.processing": "creating",
  "status.completed": "ready",
  "status.failed": "failed",
  "status.expired": "expired",

  yourCover: "Your cover",
  "badge.idle": "Ready when you are",
  "badge.queued": "In the queue",
  "badge.dispatched": "Starting",
  "badge.processing": "Creating",
  "badge.completed": "Ready to play",
  "badge.failed": "Needs another try",
  "badge.expired": "Expired",
  emptyTitle: "Make something that sounds like you.",
  emptyHint: "Your finished cover will appear here.",
  originally: "Originally by {artist}",
  "stage.preparing": "Getting your voice ready…",
  "stage.separating": "Separating the vocals from the music…",
  "stage.converting": "Singing the song in your voice…",
  "stage.mixing": "Mixing your track…",
  "stage.uploading": "Finishing up…",
  queuePosition: "You're number {n} in line. You can leave this page open or come back later.",
  queueNext: "You're next in line.",
  dispatchedText: "Warming up the studio. The first cover after a quiet spell takes a little longer.",
  processingText: "Creating your cover. This usually takes a few minutes.",
  completedText: "Your voice. A fresh take. Press play.",
  expiredText: "This cover was deleted after the storage period. Make a new one anytime.",
  etaMinutes: "About {n} min left",
  etaSoon: "Almost done",
  downloadMp3: "Download MP3",
  availableFor: "Available for {time}, then deleted automatically.",
  days: "{n} days",
  hours: "{n} hours",
  deleteCover: "Delete this cover",

  shareTitle: "Share a clip",
  shareHint: "Make a vertical video with your voice for TikTok, Reels or your WhatsApp status.",
  clipStart: "Starts at {time}",
  clipLength: "Length",
  secondsShort: "{n} s",
  preview: "Play this part",
  stopPreview: "Stop",
  makeVideo: "Make video",
  makingVideo: "Making your video…",
  share: "Share",
  downloadMp4: "Download MP4",
  shareText: "My voice on “{title}” 🎤 Make yours:",
  newClip: "Make a different clip",

  tabGuided: "Sing this song",
  tabFree: "Any song",
  guidedIntro: "Listen to this part, then sing it back. Your cover sounds best when you sing the same song.",
  listen: "Listen to the part",
  stopListening: "Stop",
  headphones: "I'm wearing headphones: play the music while I sing",
  noHeadphones: "No headphones? You'll sing without the music, so it doesn't leak into your recording.",
  withMusicHint: "After a 3-second countdown the music starts. Sing along until it ends.",
  startSingAlong: "Sing along",
  startSolo: "Start singing",
  getReady: "Get ready…",
  singNow: "Sing now!",
  freeTip: "Sing, don't speak. Any song works: 10–20 seconds in your comfortable range, in a quiet room.",
  keepGoing: "Keep going… at least {n} seconds.",
  soundingGood: "Sounding good. Stop anytime ({n} s left).",
  listenBack: "Listen back, or record another take.",
  upTo: "Up to {n} seconds. Phone close to your mouth, in a quiet room.",
  stopRecording: "Stop recording",
  recordAgain: "Record again",
  startRecording: "Start recording",
  haveRecording: "Already have a recording?",
  uploadFile: "Upload an audio file",
  remove: "Remove",
  yourRecording: "Your recording",
  singAlongTake: "Your sing-along",
  takeShort: "That take was {s} seconds. Sing for at least {min} seconds.",
  niceTake: "Nice take. Listen back, then create your cover.",
  fileTooBig: "Choose an audio file smaller than {mb} MB.",
  fileShort: "That file is {s} seconds. Use at least {min} seconds of singing.",
  firstSeconds: "We'll use the first {n} seconds.",
  guideFailed: "Couldn't play the music. Check your connection and try again.",

  // Error codes from the API and the recorder.
  "err.network": "We couldn't reach the studio. Check your connection and try again.",
  "err.bad_request": "Invalid request.",
  "err.rate_limited": "Too many requests. Slow down a little.",
  "err.not_found": "Cover not found.",
  "err.consent_required": "Please confirm this is your own voice.",
  "err.unknown_song": "Choose a song from the list.",
  "err.too_many_attempts": "Too many attempts. Please wait a few minutes.",
  "err.turnstile_failed": "We couldn't verify you're human. Please complete the check and try again.",
  "err.too_large": "Recordings must be smaller than {mb} MB.",
  "err.empty_recording": "The recording is empty.",
  "err.decode_timeout": "This recording took too long to read. Try a shorter clip.",
  "err.unreadable": "We couldn't read this audio. Record in the browser or choose a WAV, MP3, M4A or WebM file.",
  "err.too_short": "Your recording is {seconds} seconds long. Sing for at least {min} seconds.",
  "err.silent": "We couldn't hear any singing. Check your microphone and sing a little louder.",
  "err.no_singing": "We couldn't hear a clear singing voice. Sing the melody out loud, close to the microphone, without music playing from a speaker.",
  "err.sounds_like_speech": "That sounded like talking. Sing it: hold the notes the way you would in the song.",
  "err.active_session": "You already have a cover in progress. Wait for it to finish first.",
  "err.active_ip": "Too many covers are in progress from your network. Please wait a little.",
  "err.hourly_limit": "You've made a lot of covers this hour. Please try again later.",
  "err.daily_limit": "You've reached today's cover limit. Please come back tomorrow.",
  "err.global_limit": "The studio has reached today's limit. Please come back tomorrow.",
  "err.queue_full": "The studio is very busy right now. Please try again in a few minutes.",
  "err.not_available": "This isn't available any more.",
  "err.video_limit": "You've made a lot of videos this hour. Please try again later.",
  "err.video_busy": "Lots of people are making videos right now. Try again in a minute.",
  "err.video_failed": "We couldn't make a video of this cover. Please try again.",
  "err.server_error": "Something went wrong on our side. Please try again.",
  "err.job_failed": "Something went wrong while making your cover. Please try again.",
  "err.job_timeout": "Your cover took too long to make. Please try again.",
  "err.job_busy": "The studio was too busy to start your cover. Please try again later.",
  "err.job_restarted": "The studio restarted while making your cover. Please try again.",
  "err.song_gone": "This song is no longer available.",
  "err.no_recorder": "Recording isn't available in this browser. You can upload an audio file instead.",
  "err.mic_blocked": "Microphone access was blocked. Allow it in your browser settings, or upload an audio file.",
  "err.mic_failed": "We couldn't open your microphone. Check your input device, or upload an audio file.",
  "err.recording_stopped": "Recording stopped unexpectedly. Please try again.",
  "err.turnstile_error": "The human check couldn't load. Refresh the page and try again.",
  "err.turnstile_blocked": "The human check couldn't load. Disable content blockers for this site and refresh.",
  "err.generic": "Something went wrong. Please try again.",
};

export type MessageKey = keyof typeof en;

const ne: Record<MessageKey, string> = {
  beta: "बिटा",
  switchTo: "English",
  switchLabel: "View in English",
  eyebrow: "थोरै स्वर, पूरै नयाँ गीत",
  h1a: "तपाईंको मनपर्ने गीत।",
  h1b: "तपाईंकै आवाजमा।",
  intro: "गीत छान्नुहोस्, केही लाइन गाउनुहोस्, अनि पूरै गीत आफ्नै आवाजमा सुन्नुहोस्।",
  step1: "गीत छान्नुहोस्",
  loadingSongs: "गीतहरू आउँदैछन्…",
  step2: "आफ्नो आवाज थप्नुहोस्",
  consent: "यो मेरो आफ्नै आवाज हो, र म यसलाई आफ्नै लागि कभर बनाउन प्रयोग गर्दैछु।",
  submit: "मेरो कभर बनाउनुहोस्",
  submitting: "अपलोड हुँदैछ…",
  inProgress: "तपाईंको कभर बन्दैछ",
  uploadingMsg: "तपाईंको रेकर्डिङ अपलोड हुँदैछ…",
  queuedMsg: "तपाईंको कभर बन्न सुरु भयो। सामान्यतया केही मिनेट लाग्छ।",
  footnote: "खाता चाहिँदैन। कभर बनेपछि तपाईंको रेकर्डिङ तुरुन्तै मेटिन्छ, र कभरहरू {days} दिनपछि मेटिन्छन्।",
  deleteConfirm: "“{title}” को कभर मेटाउने? मेटाएपछि फिर्ता आउँदैन।",
  deleteFailed: "कभर मेटाउन सकिएन।",
  historyTitle: "तपाईंका कभरहरू",
  refresh: "रिफ्रेस",
  historyEmpty: "यो ब्राउजरमा बनाएका कभरहरू यहाँ देखिन्छन्।",
  footer: "कभरहरू AI ले रमाइलोका लागि बनाएका हुन्। यिनलाई मूल कलाकारको काम भनेर नदेखाउनुहोस्।",
  unavailable: "स्टुडियो अहिले उपलब्ध छैन।",
  "status.queued": "लाइनमा",
  "status.dispatched": "सुरु हुँदै",
  "status.processing": "बन्दैछ",
  "status.completed": "तयार",
  "status.failed": "असफल",
  "status.expired": "म्याद सकियो",

  yourCover: "तपाईंको कभर",
  "badge.idle": "तपाईं तयार हुँदा",
  "badge.queued": "लाइनमा छ",
  "badge.dispatched": "सुरु हुँदैछ",
  "badge.processing": "बन्दैछ",
  "badge.completed": "सुन्न तयार",
  "badge.failed": "फेरि प्रयास गर्नुहोस्",
  "badge.expired": "म्याद सकियो",
  emptyTitle: "आफ्नै जस्तो सुनिने गीत बनाउनुहोस्।",
  emptyHint: "तयार भएको कभर यहाँ देखिनेछ।",
  originally: "मूल गायक: {artist}",
  "stage.preparing": "तपाईंको आवाज तयार पार्दै…",
  "stage.separating": "गीतबाट स्वर र संगीत छुट्याउँदै…",
  "stage.converting": "तपाईंको आवाजमा गीत गाउँदै…",
  "stage.mixing": "ट्र्याक मिलाउँदै…",
  "stage.uploading": "अन्तिम चरणमा…",
  queuePosition: "तपाईं लाइनमा {n} नम्बरमा हुनुहुन्छ। यो पेज खुला राख्न वा पछि फर्किन सक्नुहुन्छ।",
  queueNext: "अब तपाईंकै पालो।",
  dispatchedText: "स्टुडियो तयार हुँदैछ। केही बेर खाली भएपछिको पहिलो कभरमा अलि बढी समय लाग्छ।",
  processingText: "तपाईंको कभर बन्दैछ। सामान्यतया केही मिनेट लाग्छ।",
  completedText: "तपाईंकै आवाज, नयाँ अन्दाज। प्ले थिच्नुहोस्।",
  expiredText: "भण्डारण अवधि सकिएपछि यो कभर मेटियो। जुनसुकै बेला नयाँ बनाउनुहोस्।",
  etaMinutes: "करिब {n} मिनेट बाँकी",
  etaSoon: "लगभग सकियो",
  downloadMp3: "MP3 डाउनलोड",
  availableFor: "{time}सम्म उपलब्ध, त्यसपछि आफैं मेटिन्छ।",
  days: "{n} दिन",
  hours: "{n} घण्टा",
  deleteCover: "यो कभर मेटाउनुहोस्",

  shareTitle: "क्लिप सेयर गर्नुहोस्",
  shareHint: "TikTok, Reels वा WhatsApp स्टाटसका लागि आफ्नो आवाजको ठाडो भिडियो बनाउनुहोस्।",
  clipStart: "{time} बाट सुरु",
  clipLength: "लम्बाइ",
  secondsShort: "{n} सेकेन्ड",
  preview: "यो भाग सुन्नुहोस्",
  stopPreview: "रोक्नुहोस्",
  makeVideo: "भिडियो बनाउनुहोस्",
  makingVideo: "भिडियो बन्दैछ…",
  share: "सेयर गर्नुहोस्",
  downloadMp4: "MP4 डाउनलोड",
  shareText: "“{title}” मेरो आवाजमा 🎤 तपाईं पनि बनाउनुहोस्:",
  newClip: "अर्को क्लिप बनाउनुहोस्",

  tabGuided: "यही गीत गाउनुहोस्",
  tabFree: "जुनसुकै गीत",
  guidedIntro: "यो भाग सुन्नुहोस्, अनि त्यही गाउनुहोस्। त्यही गीत गाउँदा कभर सबैभन्दा राम्रो बन्छ।",
  listen: "भाग सुन्नुहोस्",
  stopListening: "रोक्नुहोस्",
  headphones: "मैले हेडफोन लगाएको छु: गाउँदा संगीत बजाउनुहोस्",
  noHeadphones: "हेडफोन छैन? संगीत बिना गाउनुहोस्, ताकि संगीत रेकर्डिङमा नपसोस्।",
  withMusicHint: "३ सेकेन्डको गन्तीपछि संगीत बज्छ। संगीत नसकिउन्जेल सँगै गाउनुहोस्।",
  startSingAlong: "संगीतसँगै गाउनुहोस्",
  startSolo: "गाउन सुरु गर्नुहोस्",
  getReady: "तयार हुनुहोस्…",
  singNow: "अब गाउनुहोस्!",
  freeTip: "बोल्ने होइन, गाउनुहोस्। जुनसुकै गीत हुन्छ: शान्त कोठामा, आफूलाई सजिलो सुरमा १०–२० सेकेन्ड।",
  keepGoing: "गाइरहनुहोस्… कम्तीमा {n} सेकेन्ड।",
  soundingGood: "राम्रो छ। जुनसुकै बेला रोक्न सक्नुहुन्छ ({n} सेकेन्ड बाँकी)।",
  listenBack: "एक पटक सुन्नुहोस्, वा फेरि रेकर्ड गर्नुहोस्।",
  upTo: "बढीमा {n} सेकेन्ड। फोन मुखको नजिक राखेर, शान्त कोठामा।",
  stopRecording: "रेकर्डिङ रोक्नुहोस्",
  recordAgain: "फेरि रेकर्ड गर्नुहोस्",
  startRecording: "रेकर्डिङ सुरु गर्नुहोस्",
  haveRecording: "पहिले नै रेकर्डिङ छ?",
  uploadFile: "अडियो फाइल अपलोड गर्नुहोस्",
  remove: "हटाउनुहोस्",
  yourRecording: "तपाईंको रेकर्डिङ",
  singAlongTake: "तपाईंले गाएको",
  takeShort: "त्यो रेकर्डिङ {s} सेकेन्डको भयो। कम्तीमा {min} सेकेन्ड गाउनुहोस्।",
  niceTake: "राम्रो! एक पटक सुन्नुहोस्, अनि कभर बनाउनुहोस्।",
  fileTooBig: "{mb} MB भन्दा सानो अडियो फाइल छान्नुहोस्।",
  fileShort: "त्यो फाइल {s} सेकेन्डको छ। कम्तीमा {min} सेकेन्डको गायन चाहिन्छ।",
  firstSeconds: "पहिलो {n} सेकेन्ड मात्र प्रयोग हुनेछ।",
  guideFailed: "संगीत बजाउन सकिएन। इन्टरनेट जाँचेर फेरि प्रयास गर्नुहोस्।",

  "err.network": "स्टुडियोसम्म पुग्न सकिएन। इन्टरनेट जाँचेर फेरि प्रयास गर्नुहोस्।",
  "err.bad_request": "अनुरोध मिलेन।",
  "err.rate_limited": "धेरै अनुरोध भयो। अलि बिस्तारै।",
  "err.not_found": "कभर फेला परेन।",
  "err.consent_required": "यो तपाईंकै आवाज हो भनी पुष्टि गर्नुहोस्।",
  "err.unknown_song": "सूचीबाट गीत छान्नुहोस्।",
  "err.too_many_attempts": "धेरै प्रयास भयो। केही मिनेट पर्खनुहोस्।",
  "err.turnstile_failed": "तपाईं मानिस हो भनी पुष्टि हुन सकेन। जाँच पूरा गरेर फेरि प्रयास गर्नुहोस्।",
  "err.too_large": "रेकर्डिङ {mb} MB भन्दा सानो हुनुपर्छ।",
  "err.empty_recording": "रेकर्डिङ खाली छ।",
  "err.decode_timeout": "यो रेकर्डिङ पढ्न धेरै समय लाग्यो। छोटो क्लिप प्रयोग गर्नुहोस्।",
  "err.unreadable": "यो अडियो पढ्न सकिएन। ब्राउजरमै रेकर्ड गर्नुहोस्, वा WAV, MP3, M4A वा WebM फाइल छान्नुहोस्।",
  "err.too_short": "तपाईंको रेकर्डिङ {seconds} सेकेन्डको छ। कम्तीमा {min} सेकेन्ड गाउनुहोस्।",
  "err.silent": "कुनै गायन सुनिएन। माइक जाँच्नुहोस् र अलि ठूलो स्वरमा गाउनुहोस्।",
  "err.no_singing": "स्पष्ट गाएको स्वर सुनिएन। माइकको नजिकै, स्पिकरमा संगीत नबजाई, सुर लगाएर गाउनुहोस्।",
  "err.sounds_like_speech": "यो बोलेको जस्तो सुनियो। गीतमा जस्तै सुर तानेर गाउनुहोस्।",
  "err.active_session": "तपाईंको एउटा कभर बन्दैछ। त्यो नसकिउन्जेल पर्खनुहोस्।",
  "err.active_ip": "तपाईंको नेटवर्कबाट धेरै कभर बन्दैछन्। केही बेर पर्खनुहोस्।",
  "err.hourly_limit": "यो घण्टामा धेरै कभर बनाउनुभयो। पछि फेरि प्रयास गर्नुहोस्।",
  "err.daily_limit": "आजको कभर सीमा पुग्यो। भोलि फेरि आउनुहोस्।",
  "err.global_limit": "स्टुडियोको आजको सीमा पुग्यो। भोलि फेरि आउनुहोस्।",
  "err.queue_full": "स्टुडियो अहिले धेरै व्यस्त छ। केही मिनेटपछि प्रयास गर्नुहोस्।",
  "err.not_available": "यो अब उपलब्ध छैन।",
  "err.video_limit": "यो घण्टामा धेरै भिडियो बनाउनुभयो। पछि फेरि प्रयास गर्नुहोस्।",
  "err.video_busy": "अहिले धेरैले भिडियो बनाउँदैछन्। एक मिनेटपछि प्रयास गर्नुहोस्।",
  "err.video_failed": "यो कभरको भिडियो बनाउन सकिएन। फेरि प्रयास गर्नुहोस्।",
  "err.server_error": "हाम्रो तर्फबाट केही गडबड भयो। फेरि प्रयास गर्नुहोस्।",
  "err.job_failed": "कभर बनाउँदा केही गडबड भयो। फेरि प्रयास गर्नुहोस्।",
  "err.job_timeout": "कभर बनाउन धेरै समय लाग्यो। फेरि प्रयास गर्नुहोस्।",
  "err.job_busy": "स्टुडियो धेरै व्यस्त भएकाले कभर सुरु हुन सकेन। पछि फेरि प्रयास गर्नुहोस्।",
  "err.job_restarted": "कभर बन्दाबन्दै स्टुडियो रिस्टार्ट भयो। फेरि प्रयास गर्नुहोस्।",
  "err.song_gone": "यो गीत अब उपलब्ध छैन।",
  "err.no_recorder": "यो ब्राउजरमा रेकर्ड गर्न मिल्दैन। बरु अडियो फाइल अपलोड गर्नुहोस्।",
  "err.mic_blocked": "माइक्रोफोनको अनुमति रोकिएको छ। ब्राउजर सेटिङमा अनुमति दिनुहोस्, वा अडियो फाइल अपलोड गर्नुहोस्।",
  "err.mic_failed": "माइक्रोफोन खोल्न सकिएन। माइक जाँच्नुहोस्, वा अडियो फाइल अपलोड गर्नुहोस्।",
  "err.recording_stopped": "रेकर्डिङ अचानक रोकियो। फेरि प्रयास गर्नुहोस्।",
  "err.turnstile_error": "मानिस हो भनी जाँच्ने बक्स लोड भएन। पेज रिफ्रेस गरेर फेरि प्रयास गर्नुहोस्।",
  "err.turnstile_blocked": "मानिस हो भनी जाँच्ने बक्स लोड भएन। यो साइटका लागि ad blocker बन्द गरेर रिफ्रेस गर्नुहोस्।",
  "err.generic": "केही गडबड भयो। फेरि प्रयास गर्नुहोस्।",
};

const DICTIONARIES: Record<Lang, Record<MessageKey, string>> = { en, ne };
const STORAGE_KEY = "cover-studio-lang";

function detectLang(): Lang {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === "ne" || saved === "en") return saved;
  } catch {
    // Storage blocked (private mode): fall through to detection.
  }
  if (navigator.languages?.some((tag) => tag.toLowerCase().startsWith("ne"))) return "ne";
  // Most phones in Nepal run in English, so the time zone is the better signal.
  // Chromium reports ICU's older spelling, "Asia/Katmandu".
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone === "Asia/Kathmandu" || zone === "Asia/Katmandu") return "ne";
  return "en";
}

/** An error the UI can translate: a code from the API (or the recorder) plus its parameters. */
export type CodedError = { code?: string; params?: Params; message?: string };

type I18n = {
  lang: Lang;
  setLang: (lang: Lang) => void;
  t: (key: MessageKey, params?: Params) => string;
  num: (value: number, digits?: number) => string;
  errorText: (error: unknown) => string;
  bytes: (value: number) => string;
  clock: (seconds: number) => string;
};

const Context = createContext<I18n | null>(null);

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(detectLang);

  useEffect(() => {
    document.documentElement.lang = lang === "ne" ? "ne" : "en";
  }, [lang]);

  const setLang = useCallback((next: Lang) => {
    setLangState(next);
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // Not persisted; the choice still applies to this visit.
    }
  }, []);

  const value = useMemo<I18n>(() => {
    const locale = lang === "ne" ? "ne-NP" : "en";
    const num = (value: number, digits = 0) =>
      new Intl.NumberFormat(locale, { maximumFractionDigits: digits, minimumFractionDigits: digits }).format(value);
    const t = (key: MessageKey, params?: Params) => {
      let text = DICTIONARIES[lang][key] ?? en[key] ?? key;
      if (params) {
        for (const [name, raw] of Object.entries(params)) {
          const shown = typeof raw === "number" ? num(raw, Number.isInteger(raw) ? 0 : 1) : raw;
          text = text.split(`{${name}}`).join(shown);
        }
      }
      return text;
    };
    const errorText = (error: unknown) => {
      const coded = (error ?? {}) as CodedError;
      const key = `err.${coded.code ?? ""}` as MessageKey;
      if (coded.code && key in en) return t(key, coded.params);
      return coded.message || t("err.generic");
    };
    const bytes = (value: number) => `${num(value / 1024 / 1024, 1)} MB`;
    const clock = (seconds: number) => {
      const whole = Math.max(0, Math.floor(seconds));
      return `${num(Math.floor(whole / 60))}:${String(whole % 60).padStart(2, "0").replace(/\d/g, (d) => num(Number(d)))}`;
    };
    return { lang, setLang, t, num, errorText, bytes, clock };
  }, [lang, setLang]);

  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useI18n(): I18n {
  const value = useContext(Context);
  if (!value) throw new Error("useI18n outside I18nProvider");
  return value;
}
