module
public import SS9L.SizeResult
import Mathlib.Tactic.NormNum
import LongFrom0To12800000

public section
namespace LongCertified
open SS9L SS9

theorem nearby (x₀ : State 3) (box : ‖x₀ - initial‖ ≤ 1/10^32) :
    Size.Detailed x₀ 100000 := by
  have H := LongFrom0To12800000.valid.early (by decide) x₀ box
  norm_num at H
  exact H

theorem epoch : Size.Detailed initial 100000 :=
  nearby initial (by simp)

#print axioms nearby
#print axioms epoch
end LongCertified
end
