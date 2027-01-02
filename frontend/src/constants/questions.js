// ❓ Questions button on the Ask page: a question set for the chosen chapter.
export const QUESTION_SET_MCQ = 10;           // multiple-choice questions
export const QUESTION_SET_DESCRIPTIVE = 10;   // descriptive (written-answer) questions
// 20 questions with answers and explanations are long: the answer may use at least this many
// output tokens even when the side panel's Max Token is lower, so it isn't cut off.
export const QUESTION_SET_MIN_TOKENS = 8000;

export const questionSetPrompt = (chapter, bookName) =>
  `From the chapter '${chapter}' of '${bookName}', make ${QUESTION_SET_MCQ} multiple-choice questions ` +
  `(four options each) and ${QUESTION_SET_DESCRIPTIVE} descriptive questions. For every question give ` +
  `the correct answer and an explanation of why it is correct.`;
