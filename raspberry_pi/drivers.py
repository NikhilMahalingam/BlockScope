"""Hardware wrappers; one acquisition thread owns all I2C operations."""
import config as c

class AnalogSensors:
    def __init__(self, i2c):
        from adafruit_ads1x15.ads1115 import ADS1115
        from adafruit_ads1x15.analog_in import AnalogIn
        self.adc = ADS1115(i2c, address=c.ADC_ADDRESS, gain=c.ADC_GAIN,
                           data_rate=c.ADC_DATA_RATE)
        self.channels = [AnalogIn(self.adc, pin) for pin in range(2)]

    def voltage(self, channel):
        return float(self.channels[channel].voltage)

    def read_nh3(self):
        return {"voltage_v": self.voltage(c.NH3_CHANNEL)}

    def read_mq135(self):
        v = self.voltage(c.MQ_CHANNEL)
        return {"adc_voltage_v": v,
                "estimated_module_voltage_v": v * (c.MQ_R_TOP + c.MQ_R_BOTTOM) / c.MQ_R_BOTTOM}

class EnvironmentalSensor:
    def __init__(self, i2c):
        import adafruit_bme680
        self.sensor = adafruit_bme680.Adafruit_BME680_I2C(i2c, address=c.BME_ADDRESS)

    def read(self):
        s = self.sensor
        return {"temperature_c": float(s.temperature),
                "humidity_pct": float(s.relative_humidity),
                "pressure_hpa": float(s.pressure), "gas_resistance_ohm": float(s.gas)}


class Display:
    def __init__(self, i2c):
        import adafruit_ssd1306
        self.oled = adafruit_ssd1306.SSD1306_I2C(
            128, 32, i2c, addr=c.OLED_ADDRESS
        )

    def update(self, latest):
        def number(sensor, key, spec, scale=1):
            value = latest.get(sensor, {}).get(key)
            return '--' if value is None else format(value * scale, spec)

        nh3 = number('nh3', 'voltage_v', '.2f')
        mq = number('mq135', 'voltage_v', '.2f')
        gas = number('bme688', 'gas_resistance_ohm', '.2f', 0.001)
        temp = number('bme688', 'temperature_c', '.1f')
        humidity = number('bme688', 'humidity_pct', '.0f')
        pressure = number('bme688', 'pressure_hpa', '.1f')

        d = self.oled
        d.fill(0)

        d.text(f'NH3:{nh3}V MQ:{mq}V', 0, 0, 1)
        d.text(f'Gas:{gas} kOhm', 0, 8, 1)
        d.text(f'T:{temp}C H:{humidity}%', 0, 16, 1)
        d.text(f'P:{pressure} hPa', 0, 24, 1)

        d.show()

    def close(self):
        self.oled.fill(0)
        self.oled.show()