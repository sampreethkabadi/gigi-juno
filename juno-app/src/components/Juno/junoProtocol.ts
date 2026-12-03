/**
 * Juno <-> robot message protocol.
 *
 * Everything travels over the same daemon connection the calibration tab uses
 * (Bluetooth Web Serial or WebSocket), one JSON object per line.
 *
 * Laptop -> robot
 *   {command: 'run', name: 'juno'}                          start the Juno activity
 *   {command: 'stop'}                                       stop it and release motors
 *   {command: 'juno', action: 'start_dose', dose}           open the dose window now
 *   {command: 'juno', action: 'input', word}                operator backup: "child said done/now/later"
 *   {command: 'juno', action: 'gesture', name}              play one gesture during the routine
 *   {command: 'juno', action: 'say', text}                  speak one line during the routine
 *   {command: 'juno', action: 'alert'}                      force the private caregiver alert
 *   {command: 'juno', action: 'set', mode?, face?, demo_timing?}
 *   {command: 'juno', action: 'reset_streak'}
 *   (Juno's gestures live in juno.py, so they only play while Juno is running.)
 *
 * Robot -> laptop (printed by juno.py as `JUNO_EVENT {...}` and forwarded by the daemon)
 *   {status: 'juno_event', type: 'state', state, prompts?, dose?}
 *   {status: 'juno_event', type: 'heard', word}
 *   {status: 'juno_event', type: 'log', dose, result, mode, prompts, time}
 *   {status: 'juno_event', type: 'alert', message, time}
 *   {status: 'juno_event', type: 'streak', streak}
 *   {status: 'juno_event', type: 'photo', jpeg_b64}
 *   {status: 'juno_event', type: 'config', mode?, face?, demo_timing?}
 */

export type JunoState =
  | 'idle'
  | 'loading'
  | 'choose_face'
  | 'waiting_window'
  | 'greet'
  | 'choose'
  | 'later_wait'
  | 'my_turn'
  | 'wait_confirm'
  | 'silent_prompt'
  | 'celebrate'
  | 'alerted'
  | 'done'
  | 'stopped';

export type ConfirmMode = 'voice' | 'photo';
export type JunoFace = 'pup' | 'cat' | 'bear';
export type DoseResult = 'confirmed' | 'not_confirmed';

export interface JunoLogEntry {
  id: string;
  time: string; // ISO
  dose: string; // "morning" | "bedtime" | free text
  result: DoseResult;
  mode: ConfirmMode | 'operator' | 'camera';
  prompts: number;
  photo?: boolean;
  parent_confirmed?: boolean;
}

// How a dose was confirmed, in parent-friendly words.
export const HOW_LABELS: Record<string, string> = {
  camera: 'Seen by camera',
  voice: 'Said "done"',
  operator: 'Operator button',
  photo: 'Photo',
};

export interface SupplyCheck {
  time: string;
  counted: number;
  expected: number | null;
  diff: number | null; // counted - expected
}
export interface Supply {
  doses_left: number | null;
  per_day: number;
  runs_out: string | null; // YYYY-MM-DD
  refill_amount: number | null;
  refilled_at: string | null;
  last_check: SupplyCheck | null;
}

export type MotorName = 'neck' | 'torso' | 'right_shoulder' | 'left_shoulder' | 'right_elbow' | 'left_elbow';
export interface Keyframe {
  time: number; // seconds from the start of the gesture
  motors: Partial<Record<MotorName, number>>; // -1..1; motors left out keep their previous value
}
export type GestureDefs = Record<string, Keyframe[]>;

// Order and hints for the gesture editor. Directions follow Gigi's existing gestures;
// check them on your robot (calibration can flip a direction).
export const MOTORS: { name: MotorName; label: string; hint: string }[] = [
  { name: 'neck', label: 'Neck', hint: '+ looks left, − looks right' },
  { name: 'torso', label: 'Torso', hint: '+ turns left, − turns right' },
  { name: 'right_shoulder', label: 'Right shoulder', hint: '+ raises the right arm' },
  { name: 'right_elbow', label: 'Right elbow', hint: 'bends the right forearm' },
  { name: 'left_shoulder', label: 'Left shoulder', hint: '− raises the left arm (mirrored)' },
  { name: 'left_elbow', label: 'Left elbow', hint: 'bends the left forearm (mirrored)' },
];

export interface JunoGesture {
  name: string; // key in BASIC_GESTURES on the robot
  label: string;
  meaning: string; // what testers should read it as
}

// Table 2 of the design plan
export const JUNO_GESTURES: JunoGesture[] = [
  { name: 'juno_hello', label: 'Hello', meaning: 'Greeting / hello' },
  { name: 'juno_point', label: 'Point', meaning: 'Look at the medicine' },
  { name: 'juno_choose', label: 'Choose', meaning: 'Pick one of two options' },
  { name: 'juno_my_turn', label: "Juno's turn", meaning: 'Me first / my turn' },
  { name: 'juno_wait', label: 'Wait', meaning: 'Wait / take your time' },
  { name: 'juno_high_five', label: 'High five', meaning: 'Celebrate / high five' },
];

// Scripted lines from section 3.2 of the design plan
export const JUNO_LINES: { label: string; text: string; gesture?: string }[] = [
  { label: 'Greeting', text: "Good morning! It's medicine time.", gesture: 'juno_hello' },
  { label: 'Offer choice', text: 'Do you want to take it now, or after your last bite?', gesture: 'juno_choose' },
  { label: "Juno's turn", text: 'My turn first... your turn!', gesture: 'juno_my_turn' },
  { label: 'Celebrate', text: "High five! That's four days in a row.", gesture: 'juno_high_five' },
];

export const STATE_LABELS: Record<JunoState, string> = {
  idle: 'Not running',
  loading: 'Loading Juno on the robot (about 30 s)…',
  choose_face: 'Child is picking a face',
  waiting_window: 'Ready: waiting for a dose',
  greet: 'Greeting the child',
  choose: 'Offering a choice',
  later_wait: 'Child chose "later" (waiting)',
  my_turn: "Juno's turn (modeling)",
  wait_confirm: 'Your turn: waiting for the sip or "done"',
  silent_prompt: 'Silent reminder on screen (prompt 2)',
  celebrate: 'Dose confirmed, celebrating',
  alerted: 'Caregiver alerted privately',
  done: 'Routine finished',
  stopped: 'Stopped',
};

// What the operator (or child) should do next, per step.
export const NEXT_STEP: Partial<Record<JunoState, string>> = {
  loading: 'Wait for Juno to finish loading.',
  choose_face: 'Child says "pup", "cat" or "bear". If Juno misses it, press the face below.',
  waiting_window: 'Press "Start dose now" to begin the routine.',
  greet: 'Juno is greeting the child.',
  choose: 'Child says "now" or "later". If Juno misses it, press the word below.',
  later_wait: 'Child says "now" when ready.',
  my_turn: 'Juno is showing its turn first.',
  wait_confirm: 'Child takes the medicine. Juno watches for the sip (camera mode) or listens for "done"/"yes". If it misses, press "done" below.',
  silent_prompt: 'Calm reminder on screen. Child says "done", or Juno alerts the caregiver.',
  celebrate: 'Dose confirmed!',
  alerted: 'Caregiver alerted. See Parent View.',
  done: 'Routine finished. Press "Start dose now" for another run.',
};

export const ACTIVE_STATES: JunoState[] = [
  'waiting_window',
  'greet',
  'choose',
  'later_wait',
  'my_turn',
  'wait_confirm',
  'silent_prompt',
  'celebrate',
  'alerted',
];
