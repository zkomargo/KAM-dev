module
public import SS9L.SizeResult
import Mathlib.Tactic.NormNum
import LongFrom0To19200000
import LongFrom19200000To128000000

public section
namespace LongCertified
open SS9L SS9

theorem nearby (x₀ : State 3) (box : ‖x₀ - initial‖ ≤ 1/10^32) :
    Size.Detailed x₀ 1000000 := by
  have H := LongFrom0To19200000.valid.later LongFrom19200000To128000000.valid ⟨rfl,rfl,rfl,rfl⟩ (by decide) x₀ box
  norm_num at H
  exact H

theorem epoch : Size.Detailed initial 1000000 :=
  nearby initial (by simp)

#print axioms nearby
#print axioms epoch
end LongCertified
end
