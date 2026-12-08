# The $n$-th non-$k$-gonal-pyramidal number: a proof of the formula (Wu's Conjecture 1)

## Summary

**Answer: the formula is correct.** For every integer $k\ge9$ and every positive integer $n$, the identity stated in the problem holds.

*Provenance.* A literature search shows that this exact statement is **Conjecture 1** of C. W. Wu, *Algorithms for complementary sequences*, Integers 25 (2025), #A95 [W, §2.2.4]. Wu proves it for $3\le k\le8$ ([W, Theorem 9]) and conjectures it for $k\ge9$. The present note proves it for every $k\ge3$, settling the conjecture affirmatively.

*Method.* Wu's method ([W, Theorem 3]) requires the "interleaving" of $\alpha(m)=\frac{(k-2)m^{3}}{6}$ with the pyramidal numbers themselves, $P_k(m-1)\le\alpha(m)\le P_k(m)$, which fails for small $m$ as soon as $k\ge9$. We instead apply the **Lambek–Moser theorem** [LM] to the shifted polynomial $Q(m)=P_k(m)-m$. Lambek–Moser gives at once (Lemma 2)
$$a(n)=n+j(n),\qquad\text{where }j(n)\text{ is determined by } Q(j)<n\le Q(j+1),$$
and the only remaining task is to show $h-1\le j(n)\le h+1$. This turns out to follow from two elementary polynomial inequalities, $Q(h-1)<\alpha(h)$ and $\alpha(h+1)<Q(h+2)$, which hold for **all** $k\ge3$ (Lemma 3). The shift by $-m$ is precisely what removes the obstruction.

The proof is self-contained; the one external result we invoke (Lambek–Moser) is restated in full and its hypotheses are verified in §2, and we also give an independent short proof of the special case we need.

---

## 0. Notation and statement

For an integer $k\ge9$ let
$$P(m)=P_k(m)=\frac{m(m+1)\bigl((k-2)m-(k-5)\bigr)}{6},\qquad m\ge1,$$
let $S=\{P(m):m\in\mathbb Z_{\ge1}\}$, and let $a(1)<a(2)<\cdots$ be the increasing enumeration of $\mathbb Z_{\ge1}\setminus S$. For $n\ge1$ put
$$h=\left\lfloor\Bigl(\frac{6n}{k-2}\Bigr)^{1/3}\right\rfloor .$$

**Theorem.** For all integers $k\ge9$ and $n\ge1$,
$$
a(n)=
\begin{cases}
n+h+1,& 6n\ge h^3(k-2)+3h^2(k-1)+h(2k-1)+6,\\[2pt]
n+h-1,& 6n\le h(h-1)\bigl(h(k-2)+k+1\bigr),\\[2pt]
n+h,&\text{otherwise}.
\end{cases}
$$
The first two conditions are mutually exclusive (Lemma 4), so the right-hand side is well defined. This is Equation (6) of [W].

---

## 1. Elementary properties of $P$

Expanding the product,
$$P(m)=\frac{(k-2)m^3+3m^2-(k-5)m}{6}. \tag{1.1}$$

**Lemma 1.** $P(m)$ is a positive integer for every $m\ge1$, $P(1)=1$, and $P$ is strictly increasing on $\mathbb Z_{\ge1}$; more precisely
$$P(m+1)-P(m)=\frac{(m+1)\bigl((k-2)m+2\bigr)}{2}\qquad(m\ge1). \tag{1.2}$$

*Proof.* Integrality: $m(m+1)$ is even, and if $3\nmid m(m+1)$ then $m\equiv1\pmod3$, so $(k-2)m-(k-5)\equiv(k-2)-(k-5)=3\equiv0\pmod3$; hence the product is divisible by $6$. $P(1)=\frac{1\cdot2\cdot(k-2-k+5)}{6}=\frac{2\cdot3}{6}=1$. For (1.2), using $P(m+1)=\frac{(m+1)(m+2)((k-2)m+3)}{6}$,
$$P(m+1)-P(m)=\frac{m+1}{6}\Bigl[(m+2)\bigl((k-2)m+3\bigr)-m\bigl((k-2)m-(k-5)\bigr)\Bigr],$$
and the bracket equals
$$(k-2)m^2+2(k-2)m+3m+6-(k-2)m^2+(k-5)m=\bigl(2k-4+3+k-5\bigr)m+6=3(k-2)m+6,$$
which gives (1.2). Since $k\ge9$ and $m\ge1$, the right side of (1.2) is positive. $\square$

Consequently $P(m)\ge P(1)=1$ for $m\ge1$, the map $m\mapsto P(m)$ is injective on $\mathbb Z_{\ge1}$, and for every real $x$
$$\#\bigl(S\cap[1,x]\bigr)=\#\{m\ge1:P(m)\le x\}. \tag{1.3}$$

## 2. Lambek–Moser and the key reduction

We first record the external result we use.

> **Theorem (Lambek–Moser [LM]).** *Let $f:\mathbb Z_{>0}\to\mathbb Z_{\ge0}$ be nondecreasing and unbounded. Define $f^*:\mathbb Z_{>0}\to\mathbb Z_{\ge0}$ by $f^*(n)=\#\{m\in\mathbb Z_{>0}:f(m)<n\}$. Then the sequences $F(n)=f(n)+n$ and $F^*(n)=f^*(n)+n$ are complementary: every positive integer occurs exactly once in the set $\{F(n):n\ge1\}\cup\{F^*(n):n\ge1\}$. Equivalently, $F^*$ is the increasing enumeration of the complement of the image of $F$.*

(For nondecreasing unbounded $f$, $f^*(n)$ is also characterised as the unique integer with $f(f^*(n))<n\le f(f^*(n)+1)$.)

Define, for integers $m\ge1$,
$$Q(m):=P(m)-m\overset{(1.1)}{=}\frac{(k-2)m^3+3m^2-(k+1)m}{6}=\frac{m\bigl((k-2)m^2+3m-(k+1)\bigr)}{6}. \tag{2.1}$$

**Lemma 2 (key reduction).** *For every $n\ge1$ there is a unique integer $j\ge1$ with*
$$Q(j)<n\le Q(j+1), \tag{2.2}$$
*and for this $j$,*
$$a(n)=n+j. \tag{2.3}$$

*Verification of the hypotheses of [LM] for $f=Q$.* By (1.2),
$$Q(m+1)-Q(m)=\frac{(m+1)((k-2)m+2)}{2}-1=\frac{m\bigl((k-2)m+k\bigr)}{2},\qquad m\ge1, \tag{2.4}$$
which is strictly positive for $m\ge1$. Hence $Q$ is strictly increasing, with $Q(1)=\frac{(k-2)+3-(k+1)}{6}=0$, so $Q$ maps $\mathbb Z_{>0}$ into $\mathbb Z_{\ge0}$ (integrality by Lemma 1) and is nondecreasing; and $Q(m)\ge Q(1)+\sum_{i=1}^{m-1}\frac{i((k-2)i+k)}{2}\to\infty$, so $Q$ is unbounded. Thus [LM] applies to $f=Q$. Moreover $F(m)=Q(m)+m=P(m)$, whose image is $S$, and $f^*(n)=\#\{m\ge1:Q(m)<n\}$ equals the unique $j$ in (2.2) — indeed $\{m\ge1:Q(m)<n\}=\{1,\dots,j\}$ because $Q$ is strictly increasing with $Q(1)=0<n$. Hence $F^*(n)=n+j$ is, by [LM], the $n$-th positive integer not in $S$; that is, (2.3).

*Independent proof (for completeness).* Existence and uniqueness of $j$ were just established. Set $x=n+j$. From $Q(j)<n$ we get $P(j)=Q(j)+j<n+j=x$. From $n\le Q(j+1)$ we get
$$x=n+j\le Q(j+1)+j=P(j+1)-1<P(j+1).$$
Thus $P(j)<x<P(j+1)$. By Lemma 1 the elements of $S$ that are $\le x$ are exactly $P(1),\dots,P(j)$; in particular $x\notin S$ and, by (1.3), $\#\{m\ge1:P(m)\le x\}=j$. Hence the number of integers in $[1,x]$ that are not in $S$ is $x-j=n$, and $x$ itself is one of them — the largest one. Therefore $x=a(n)$. $\square$

Equivalently, $j=\max\{m\ge1:Q(m)<n\}$, the "inverse" of $Q$ in the sense of Lambek–Moser. Lemma 2 converts the problem from *finding the complement of an implicitly defined sequence* to *locating $n$ between two consecutive values of the explicit cubic $Q$*.

## 3. The thresholds are $Q(h)$ and $Q(h+1)$

From (2.1), $6Q(m)=m(m-1)\bigl((k-2)m+k+1\bigr)$. Hence for every integer $h$:
$$6Q(h)=h(h-1)\bigl(h(k-2)+k+1\bigr), \tag{3.1}$$
$$6Q(h+1)=h\bigl((k-2)(h+1)^2+3(h+1)-(k+1)\bigr)=(k-2)h^3+3(k-1)h^2+(2k-1)h. \tag{3.2}$$
(For (3.2): $(k-2)(h^2+2h+1)+3h+3-k-1=(k-2)h^2+(2k-1)h$.)

Since $n$ is an integer and $Q$ is integer-valued,
$$6n\ge 6Q(h+1)+6\iff n>Q(h+1),\qquad 6n\le 6Q(h)\iff n\le Q(h). \tag{3.3}$$
So the two conditions in the Theorem say exactly $n>Q(h+1)$ and $n\le Q(h)$. (They are also exactly the two conditions $n+h\ge P(h+1)$ and $n+h\le P(h)$ in Eq. (2) of [W].)

## 4. $j$ is within $1$ of $h$

By definition of $h$ (and $k\ge9$, so $k-2>0$),
$$(k-2)h^3\le 6n<(k-2)(h+1)^3. \tag{4.1}$$
Write $\alpha(m)=\frac{(k-2)m^3}{6}$, so that (4.1) reads $\alpha(h)\le n<\alpha(h+1)$.

**Lemma 3.** $h-1\le j\le h+1$, where $j$ is as in Lemma 2.

*Proof.* **Upper bound: $\alpha(h+1)<Q(h+2)$.** Applying (3.2) with $h$ replaced by $h+1$,
$$6Q(h+2)=(k-2)(h+1)^3+3(k-1)(h+1)^2+(2k-1)(h+1)>(k-2)(h+1)^3 ,$$
the inequality because $k\ge9$ and $h+1\ge1$ make both added terms positive. Combined with (4.1), $6n<6Q(h+2)$, so $n<Q(h+2)$, hence $n\le Q(h+2)$. If $j\ge h+2$, then $Q(h+2)\le Q(j)<n$ by monotonicity of $Q$ — a contradiction. Hence $j\le h+1$.

**Lower bound: $Q(h-1)<\alpha(h)$.** If $h\le1$ then $h-1\le0<1\le j$ and there is nothing to prove. Let $h\ge2$. Using $6Q(h-1)=(h-1)(h-2)\bigl((k-2)h+3\bigr)$ (from (2.1) with $m=h-1\ge1$),
$$(k-2)h^3-6Q(h-1)=(3k-9)h^2-(2k-13)h-6=h\bigl((3k-9)h-(2k-13)\bigr)-6 .$$
Since $3k-9>0$ and $h\ge2$,
$$(3k-9)h-(2k-13)\ge 2(3k-9)-(2k-13)=4k-5,$$
so $(k-2)h^3-6Q(h-1)\ge(4k-5)h-6\ge 2(4k-5)-6=8k-16>0$. Hence $6Q(h-1)<(k-2)h^3\le 6n$, so $Q(h-1)<n$. If $j\le h-2$ then $n\le Q(j+1)\le Q(h-1)$ — a contradiction. Hence $j\ge h-1$. $\square$

## 5. Proof of the Theorem

Let $j$ be as in Lemma 2, so that $a(n)=n+j$ and $Q(j)<n\le Q(j+1)$; recall $j=\max\{m\ge1:Q(m)<n\}$. By Lemma 3, $j\in\{h-1,h,h+1\}$. By (3.3) we must show:
$$j=h+1\iff n>Q(h+1),\qquad j=h-1\iff n\le Q(h),\qquad j=h\iff Q(h)<n\le Q(h+1).$$

- **Case 1: $n>Q(h+1)$.** Then $h+1\in\{m\ge1:Q(m)<n\}$, so $j\ge h+1$; with Lemma 3, $j=h+1$. Hence $a(n)=n+h+1$.
- **Case 2: $n\le Q(h)$.** Then $Q(j)<n\le Q(h)$; since $Q$ is strictly increasing on $\mathbb Z_{\ge1}$ and $h\ge1$ here (for $h=0$ the inequality $n\le Q(0)=0$ is impossible), $j<h$, i.e. $j\le h-1$; with Lemma 3, $j=h-1$. Hence $a(n)=n+h-1$.
- **Case 3: $Q(h)<n\le Q(h+1)$.** Then $j=h$ by the uniqueness in Lemma 2. Hence $a(n)=n+h$.

By (3.3) these are exactly the three cases of the Theorem. $\blacksquare$

**Lemma 4 (well-definedness).** The conditions in Cases 1 and 2 are mutually exclusive.

*Proof.* If $h=0$, Case 2 reads $6n\le0$, impossible. If $h\ge1$, then by (2.4)
$$6Q(h+1)+6-6Q(h)=3h\bigl((k-2)h+k\bigr)+6\ge 3k+6>0,$$
so $6n\ge6Q(h+1)+6$ and $6n\le6Q(h)$ cannot both hold. $\square$

---

## 6. Remarks

**6.1. Where $k\ge9$ is used.** Nowhere essential: the proof uses only $k\ge3$. (Lemma 1 needs $(k-2)m+2>0$ for all $m\ge1$, i.e. $k\ge2$; (2.4) likewise needs $k\ge2$; Lemma 3 needs $8k-16>0$, i.e. $k\ge3$; $h$ is defined for $k\ne2$.) Hence:

> **Corollary.** The formula of the Theorem holds for every integer $k\ge3$ (e.g. for the tetrahedral numbers $k=3$ and the square-pyramidal numbers $k=4$).

As a check independent of the proof, the formula was verified by direct brute-force enumeration of $a(n)$ for all $3\le k\le39$ with $n\le2\times10^5$, for $k\in\{40,50,64,100,128,200,257,500,1000,1024,10^4,10^5,10^6\}$ with $n\le2\times10^4$, and for $k\in\{9,10,12,17,100\}$ with $n\le2\times10^6$; no discrepancy was found.

For $k=2$ one has $P_2(m)=m(m+1)/2$ (triangular numbers) and $h$ is undefined, but Lemma 2 still gives the $n$-th non-triangular number as $n+j$ with $j(j-1)/2<n\le j(j+1)/2$, i.e. $j=\lceil(\sqrt{8n+1}-1)/2\rceil$ — the classical formula [LM, Example 5].

**6.2. All three cases occur, and the piecewise structure is genuine.** For a fixed $h$, the values of $n$ with $\lfloor(6n/(k-2))^{1/3}\rfloor=h$ are those with $(k-2)h^3\le6n<(k-2)(h+1)^3$. Comparing this window with $[6Q(h),\,6Q(h+1)+6]$ and using
$$6Q(h)-(k-2)h^3=h\bigl(3h-k-1\bigr),\qquad (k-2)(h+1)^3-6Q(h+1)=-3h^2+(k-5)h+k-2,$$
one gets: Case 3 is nonempty for every $h\ge0$; Case 2 is nonempty exactly when $h\ge(k+1)/3$; Case 1 is nonempty exactly when $-3h^2+(k-5)h+k-8>0$ (which holds for all small $h$, e.g. for $h=1$, where $n=k$ gives $a(k)=k+2$, but fails for $h\gtrsim k/3$).

**6.3. Relation to the real inverse.** The polynomial $Q(m)=\bigl((k-2)m^3+3m^2-(k+1)m\bigr)/6$ has $Q'(m)=\bigl(3(k-2)m^2+6m-(k+1)\bigr)/6>0$ for $m\ge1$, so for each $n\ge1$ the equation $Q(m)=n$ has a unique real root $\rho_n>1$, and the integer $j$ of Lemma 2 is $j=\lceil\rho_n\rceil-1$. The Theorem thus says that $\lceil\rho_n\rceil-1$ is within $1$ of $h=\lfloor(6n/(k-2))^{1/3}\rfloor$ — the natural proxy for $\rho_n$ obtained by keeping only the leading term of $Q$ — and identifies the three possibilities exactly.

**6.4. The general principle.** Lemma 2 is completely general (it is Lambek–Moser): if $f:\mathbb Z_{>0}\to\mathbb Z_{\ge0}$ is nondecreasing and unbounded, then the $n$-th positive integer not of the form $f(m)+m$ equals $n+j$, where $j$ is determined by $f(j)<n\le f(j+1)$. The whole difficulty for a specific polynomial $P$ is to locate $j$ (for $f=P-\mathrm{id}$) within a small set of explicit candidates; for our cubic this is Lemma 3.

**6.5. Why this succeeds where [W, Theorem 3] stops.** Wu computes the complement through $[\mathrm W,\text{Theorem 2}]$, $a(n)=n+A(n)+\llbracket n+A(n)\ge P(A(n)+1)\rrbracket$ with $A(n)=\#\{m\ge1:P(m)\le n\}$ (valid whenever $P(m+1)-P(m)\ge m$, which holds for all $k\ge3$), and then makes $A(n)$ explicit by means of an *interleaving function* $\alpha$ with $P(m-1)\le\alpha(m)\le P(m)$ for all $m$ ([W, Theorem 3]); this pins $A(n)\in\{h-1,h\}$, $h=\max\{m:\alpha(m)\le n\}$, and yields Eq. (2) of [W], which is our formula. For $\alpha(m)=(k-2)m^3/6$ the right-hand inequality $\alpha(m)\le P(m)$ reads $m(3m+5-k)/6\ge0$, which fails for $m<(k-5)/3$ when $k\ge9$ (e.g. $\alpha(1)=7/6>P_9(1)=1$); indeed then $A(n)=h+1$ can occur ($k=9$, $n=1$), outside the range that Theorem 3 allows, which is why the formula was left as a conjecture.

In the present approach the counting function that enters is not $A(n)$ but $j(n)=\#\{m:Q(m)<n\}$ with $Q=P-\mathrm{id}$, and what is needed is not interleaving of $\alpha$ with $P$ but only the one-step-relaxed bound $Q(h-1)<\alpha(h)\le n<\alpha(h+1)<Q(h+2)$. Since $6\bigl(Q(m)-\alpha(m)\bigr)=m(3m-k-1)$ and $Q(m+1)-Q(m)=m((k-2)m+k)/2$, the discrepancy between $Q$ and $\alpha$ is always dominated by the gap of $Q$, uniformly for $k\ge3$ (Lemma 3). In this sense the shift by $-m$ is exactly what removes the obstruction.

---

## References

[LM] J. Lambek and L. Moser, *Inverse and complementary sequences of natural numbers*, Amer. Math. Monthly **61** (1954), no. 7, 454–458. DOI 10.1080/00029890.1954.11988496.

[W] C. W. Wu, *Algorithms for complementary sequences*, Integers **25** (2025), #A95 (Received 9/9/24, Accepted 9/30/25, Published 11/5/25); preprint arXiv:2409.05844. See §2.2.4, Theorem 9, Corollary 4, Conjecture 1.

Further literature located during the search (context only; not used in the proof): R. Honsberger, *Ingenuity in Mathematics*, MAA New Mathematical Library 23, 1970, Essay 12; A. S. Fraenkel, *Complementing and exactly covering sequences*, J. Combin. Theory Ser. A 14 (1973), 8–20, and *Complementary systems of integers*, Amer. Math. Monthly 84 (1977), 114–115; R. D. Nelson, *Sequences which omit powers*, Math. Gaz. 72 (1988), 208–211; A. J. dos Reis and D. M. Silberger, *Generating nonpowers by formula*, Math. Mag. 63 (1990), 53–55; M. A. Nyblom, *Some curious sequences involving floor and ceiling functions*, Amer. Math. Monthly 109 (2002), 559–564; C. Mortici, *Remarks on complementary sequences*, Fibonacci Quart. 48 (2010), 343–347; B. Farhi, *An explicit formula generating the non-Fibonacci numbers*, arXiv:1105.1127; OEIS A000037 (non-squares), A014132 (non-triangulars), A145397 (non-tetrahedrals, $k=3$), A302058 (non-square-pyramidals, $k=4$), A376745 (non-pentagonal-pyramidals, $k=5$). No OEIS entry exists for the complement of the $k$-gonal-pyramidal numbers with $k\ge6$.
