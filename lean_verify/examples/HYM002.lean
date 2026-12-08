import Mathlib

def fib : ℕ → ℕ
  | 0 => 0
  | 1 => 1
  | n + 2 => fib (n + 1) + fib n

def cat (n : ℕ) : ℕ := Nat.choose (2 * n) n / (n + 1)

def a (n : ℕ) : ℕ := (Finset.range (n + 1)).sum (fun k => Nat.choose n k * cat (n - k) * fib k)

example : a 0 = 0 := by native_decide
example : a 1 = 1 := by native_decide
example : a 2 = 3 := by native_decide
example : a 5 = 180 := by native_decide
example : a 10 = 385615 := by native_decide

-- log-convexity and the log-balanced upper bound for the finitely many indices
example : ∀ n ∈ Finset.Icc 2 15, a n ^ 2 < a (n - 1) * a (n + 1) := by native_decide
example : ∀ n ∈ Finset.Icc 2 15, n * (a (n - 1) * a (n + 1)) < (n + 1) * a n ^ 2 := by native_decide
