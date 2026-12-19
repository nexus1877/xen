---
name: planning-before-coding
description: A short written plan that survives contact with the compiler.
when_to_use: Before editing more than one file, or any change with a migration, API or dependency.
tags: [reasoning, planning, method]
---

# Planning before coding

## When to load this

Any change touching two or more files, any change to a public interface, any
change that adds a dependency, and any task where you notice yourself opening a
file "to see what happens".

## Procedure

1. Write five lines and no more: what changes, where, in what order, how it is
   verified, what would make you stop. A plan longer than that is a design
   document; this is a working plan.
2. Read the code you are about to change before planning the change. Plans
   written from filenames are fiction. Open the function, see how it is called,
   then plan.
3. Decide the shape of the result: function signature, route path, table column,
   response body. Interface first; implementation follows it.
4. Name what you are not doing. Scope creep is cheaper to refuse on paper than
   in a diff.
5. Identify the one existing behaviour that must not change, and note how you
   will prove it still works.

## Traps

- Planning as narration ("first I will explore, then I will implement") which
  commits to nothing. Every line should name a file or a fact.
- Designing for the hypothetical next requirement. Build for the sentence in the
  task; note the extension point in one clause if it is free.
- Writing the plan after the code so it matches what you did. That is a changelog,
  not a plan, and it catches nothing.
- Skipping the "what would make me stop" line, then grinding for twenty steps on
  an approach that was never going to work.

## How you know you got it right

Someone else could execute the plan without asking you a question, and the plan
predicted the files you actually touched. If the plan and the diff diverged, you
learned something: say what.
