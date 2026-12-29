#!/usr/bin/env python3
"""
Turn a raw IQ capture into aligned, averaged side-channel traces.
"""
import numpy as np

from matplotlib import pyplot as plt
from matplotlib import mlab

from scipy import signal
from scipy.signal import butter, lfilter

#
# Filter creation functions taken from https://stackoverflow.com/a/12233959
#
def butter_bandstop(lowcut, highcut, fs, order=5):
    nyq = 0.5 * fs
    low = lowcut / nyq
    high = highcut / nyq
    b, a = butter(order, [low, high], btype='bandstop')
    return b, a

def butter_bandstop_filter(data, lowcut, highcut, fs, order=5):
    b, a = butter_bandstop(lowcut, highcut, fs, order=order)
    y = lfilter(b, a, data)
    return y

def butter_bandpass(lowcut, highcut, fs, order=5):
    nyq = 0.5 * fs
    low = lowcut / nyq
    high = highcut / nyq
    b, a = butter(order, [low, high], btype='band')
    return b, a

def butter_bandpass_filter(data, lowcut, highcut, fs, order=5):
    b, a = butter_bandpass(lowcut, highcut, fs, order=order)
    y = lfilter(b, a, data)
    return y

def butter_lowpass(cutoff, fs, order=5):
    nyq = 0.5 * fs
    normal_cutoff = cutoff / nyq
    b, a = butter(order, normal_cutoff, btype='low', analog=False)
    return b, a

def butter_lowpass_filter(data, cutoff, fs, order=5):
    b, a = butter_lowpass(cutoff, fs, order=order)
    y = lfilter(b, a, data)
    return y

def butter_highpass(cutoff, fs, order=5):
    nyq = 0.5 * fs
    normal_cutoff = cutoff / nyq
    b, a = butter(order, normal_cutoff, btype='high', analog=False)
    return b, a

def butter_highpass_filter(data, cutoff, fs, order=5):
    b, a = butter_highpass(cutoff, fs, order=order)
    y = lfilter(b, a, data)
    return y

def find_starts(config, data):
    """
    Find the starts of interesting activity in the signal.

    The result is a list of indices where interesting activity begins, as well
    as the trigger signal and its average.
    """

    trigger = butter_bandpass_filter(
        data, config.bandpass_lower, config.bandpass_upper,
        config.sampling_rate, 6)
    trigger = np.absolute(trigger)
    trigger = butter_lowpass_filter(
        trigger, config.lowpass_freq,config.sampling_rate, 6)

    # transient = 0.0005
    # start_idx = int(transient * config.sampling_rate)
    start_idx = 0
    average = np.average(trigger[start_idx:])
    maximum = np.max(trigger[start_idx:])
    minimum = np.min(trigger[start_idx:])
    middle = (maximum - minimum) / 2
    if average < 1.1*middle:
        print("")
        print("Adjusting average to avg + (max - avg) / 2")
        average = average + (maximum - average) / 2
    offset = -int(config.trigger_offset * config.sampling_rate)

    if config.trigger_rising:
        trigger_fn = lambda x, y: x > y
    else:
        trigger_fn = lambda x, y: x < y

    # The cryptic numpy code below is equivalent to looping over the signal and
    # recording the indices where the trigger crosses the average value in the
    # direction specified by config.trigger_rising. It is faster than a Python
    # loop by a factor of ~1000, so we trade readability for speed.
    trigger_signal = trigger_fn(trigger, average)[start_idx:]
    starts = np.where((trigger_signal[1:] != trigger_signal[:-1])
                      * trigger_signal[1:])[0] + start_idx + offset + 1
    if trigger_signal[0]:
        starts = np.insert(starts, 0, start_idx + offset)

    # plt.plot(data)
    # plt.plot(trigger*100)
    # plt.axhline(y=average*100)
    # plt.show()

    return starts, trigger, average

# The part that uses a frequency component as trigger was initially
# inspired by https://github.com/bolek42/rsa-sdr
# The code below contains a few hacks to deal with all possible errors we
# encountered with different radios and setups. It is not very clean but it is
# quite stable.
def extract(capture_file, config, average_file_name=None, plot=False):
    """
    Post-process a GNUradio capture to get a clean and well-aligned trace.

    The configuration is a reproduce.AnalysisConfig tuple. The optional
    average_file_name specifies the file to write the average to (i.e. the
    template candidate).
    """
    template = np.load(config.template_name) if config.template_name else None
    trace_length = int(config.signal_length * config.sampling_rate)
    if template is not None and len(template) != trace_length:
        print("WARNING: Template length doesn't match collection parameters. "
              "Is this the right template?")

    # A single bad capture must not stop a long collection. When no trace can be
    # extracted we return zeros, which are discarded when loading the traces.
    empty = np.zeros(len(template) if template is not None else trace_length)

    data = np.fromfile(capture_file, dtype=np.complex64)
    if len(data) == 0:
        print("Warning! empty data, replacing with zeros")
        return empty

    # cut useless transient
    data = data[int(config.drop_start * config.sampling_rate):]
    if len(data) == 0:
        print("Warning! empty data after drop start, replacing with zeros")
        return empty

    # polar discriminator
    # fdemod = data[1:] * np.conj(data[:-1])
    # fdemod = np.angle(fdemod)
    # data = fdemod

    data = np.absolute(data)

    #
    # extract/align trace with trigger frequency + autocorrelation
    #
    trace_starts, trigger, trigger_avg = find_starts(config, data)

    # extract at trigger + autocorrelate with the first to align
    cutoff = config.sampling_rate / 4
    template_lpf = None
    traces = []
    for start in trace_starts:
        if len(traces) >= config.num_traces_per_point:
            break

        stop = start + trace_length

        if stop > len(data):
            break

        # The trigger offset reaches before the beginning of the capture.
        if start < 0:
            continue

        trace = data[start:stop]
        if template is None:
            template = trace
            continue

        if template_lpf is None:
            template_lpf = butter_lowpass_filter(template, cutoff,
                    config.sampling_rate)
        trace_lpf = butter_lowpass_filter(trace, cutoff, config.sampling_rate)

        correlation = signal.correlate(trace_lpf**2, template_lpf**2)
        if max(correlation) <= config.min_correlation:
            continue

        shift = np.argmax(correlation) - (len(template)-1)
        # Aligning moved the trace over one end of the capture.
        if start + shift < 0 or stop + shift > len(data):
            continue
        traces.append(data[start+shift:stop+shift])

    if len(traces) == 0:
        print("Warning! no trace found in the capture, replacing with zeros")
        return empty

    avg = np.average(traces, axis=0)

    if average_file_name:
        np.save(average_file_name, avg)

    if plot:
        plot_results(config, data, trigger, trigger_avg, trace_starts, traces)

    std = np.std(traces,axis=0)

    print("Extracted ")
    print("Number = ",len(traces))
    print("avg[Max(std)] = %.2E"%avg[std.argmax()])
    print("Max(u) = Max(std) = %.2E"%(max(std)))
    print("Max(u_rel) = %.2E"%(100*max(std)/avg[std.argmax()]),"%")

    if config.keep_all:
        return traces
    return avg

def plot_results(config, data, trigger, trigger_average, starts, traces):
    plt.subplots_adjust(hspace = 0.6)
    plt.subplot(4, 1, 1)

    t = np.linspace(0,len(data) / config.sampling_rate, len(data))
    plt.plot(t, data)
    plt.title("Time domain capture")
    plt.xlabel("time [s]")
    plt.ylabel("normalized amplitude")

    plt.plot(t, trigger*100)
    plt.axhline(y=trigger_average*100, color='y')
    trace_length = int(config.signal_length * config.sampling_rate)
    for start in starts:
        stop = start + trace_length
        plt.axvline(x=start / config.sampling_rate, color='r', linestyle='--')
        plt.axvline(x=stop / config.sampling_rate, color='g', linestyle='--')

    plt.subplot(4, 1, 2)
    plt.specgram(
        data, NFFT=128, Fs=config.sampling_rate, Fc=0, detrend=mlab.detrend_none,
        window=mlab.window_hanning, noverlap=127, cmap=None, xextent=None,
        pad_to=None, sides='default', scale_by_freq=None, mode='default',
        scale='default')
    plt.title("Spectrogram")
    plt.xlabel("time [s]")
    plt.ylabel("frequency [Hz]")

    # plt.subplot(4, 1, 3)
    # plt.psd(
        # data, NFFT=1024, Fs=config.sampling_rate, Fc=0, detrend=mlab.detrend_none,
        # window=mlab.window_hanning, noverlap=0, pad_to=None,
        # sides='default', scale_by_freq=None, return_line=None)

    if(len(traces) == 0):
        print("WARNING: no encryption was extracted")
    else:
        t = np.linspace(0,len(traces[0]) / config.sampling_rate, len(traces[0]))
        plt.subplot(4, 1, 3)
        for trace in traces:
            plt.plot(t, trace / max(trace))
        plt.title("%d aligned traces" % config.num_traces_per_point)
        plt.xlabel("time [s]")
        plt.ylabel("normalized amplitude")

        plt.subplot(4,1,4)
        avg = np.average(traces, axis=0)
        plt.plot(t, avg / max(avg))
        plt.title("Average of %d traces" % config.num_traces_per_point)
        plt.xlabel("time [s]")
        plt.ylabel("normalized amplitude")

    plt.show()
