package berths

// Berth is a mooring slot a vessel can reserve.
type Berth struct {
	ID       string
	LengthCM int
}

// Fits reports whether a vessel of the given length fits the berth.
func (b Berth) Fits(lengthCM int) bool { return lengthCM <= b.LengthCM }
